"""T7: client for the ShipFast partner API (mock_api/server.py)."""
from __future__ import annotations

import datetime as dt
import time

import requests

RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_FALLBACK_DAYS = 7


class ApiError(Exception):
    """Raised for API failures. `status` is the HTTP status code, or None for a timeout/connection error."""

    def __init__(self, status, message=""):
        super().__init__(f"API error {status}: {message}")
        self.status = status


def _retry_after(response) -> float | None:
    """Seconds from a Retry-After header, or None if it is missing or not a number."""
    value = response.headers.get("Retry-After")
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        return None
    return seconds if seconds >= 0 else None


class ApiClient:
    def __init__(self, base_url, api_key, timeout=2.0, max_retries=4, backoff=0.5, sleep=time.sleep):
        """Keep every argument. Always wait with self.sleep (never time.sleep directly): tests replace it."""
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff = backoff
        self.sleep = sleep
        self._rates_cache: dict[dt.date, dict] = {}   # day asked for -> rates dict
        self._no_rates: set[dt.date] = set()           # days the API already answered 404 for

    def get_json(self, path, params=None):
        """GET base_url + path with retries. Returns the parsed JSON body."""
        url = self.base_url + (path if path.startswith("/") else "/" + path)
        headers = {"X-API-Key": self.api_key}
        last_status = None

        for attempt in range(self.max_retries + 1):          # 1 first try + max_retries retries
            wait = None
            try:
                response = requests.get(url, headers=headers, params=params, timeout=self.timeout)
            except (requests.Timeout, requests.ConnectionError) as exc:
                last_status = None                             # no HTTP status for a timeout / no connection
                message = type(exc).__name__
            else:
                if response.status_code == 200:
                    return response.json()
                last_status = response.status_code
                message = response.text[:200]
                if last_status not in RETRY_STATUSES:          # 401, 404, ...: fail at once, no retry
                    raise ApiError(last_status, message)
                wait = _retry_after(response)

            if attempt < self.max_retries:                     # before retry number k = attempt
                self.sleep(wait if wait is not None else self.backoff * 2 ** attempt)

        raise ApiError(last_status, f"gave up after {self.max_retries} retries: {message}")

    def get_rates(self, day: dt.date) -> dict:
        """Rates for `day` (or the closest earlier day that has rates, at most 7 days back). Cached."""
        day = _as_date(day)
        if day in self._rates_cache:
            return self._rates_cache[day]

        for back in range(MAX_FALLBACK_DAYS + 1):              # day itself, then up to 7 days back
            candidate = day - dt.timedelta(days=back)
            if candidate in self._no_rates:
                continue
            if candidate in self._rates_cache:
                rates = self._rates_cache[candidate]
            else:
                try:
                    rates = self.get_json("/rates", {"date": candidate.isoformat()})["rates"]
                except ApiError as exc:
                    if exc.status == 404:                      # no rates that day: try the previous one
                        self._no_rates.add(candidate)
                        continue
                    raise
                self._rates_cache[candidate] = rates
            self._rates_cache[day] = rates
            return rates

        raise ApiError(404, f"no rates for {day} or the {MAX_FALLBACK_DAYS} days before")

    def get_rate(self, day: dt.date, currency: str) -> float:
        """Units of `currency` per 1 USD on `day`. USD is always 1.0 (no request)."""
        currency = currency.strip().upper()
        if currency == "USD":
            return 1.0
        rates = self.get_rates(day)
        if currency not in rates:
            raise ApiError(None, f"no {currency} rate for {day}")
        return float(rates[currency])

    def get_all_customers(self) -> list:
        """Every customer, following next_page until it is null."""
        customers, page = [], 1
        while page is not None:
            body = self.get_json("/customers", {"page": page})
            customers.extend(body["items"])
            page = body.get("next_page")
        return customers


def _as_date(day) -> dt.date:
    """Accept a date, a datetime/Timestamp or an ISO string."""
    if isinstance(day, str):
        return dt.date.fromisoformat(day)
    if isinstance(day, dt.datetime):          # datetime (and pandas Timestamp) is a subclass of date
        return day.date()
    return day
