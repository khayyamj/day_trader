"""Twelve Data API client for market data."""
import httpx
from typing import Optional, Dict, Any, List
from datetime import datetime, date
from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger("twelve_data_client")


class TwelveDataError(Exception):
    """Base exception for Twelve Data API errors."""
    pass


class RateLimitError(TwelveDataError):
    """Raised when API rate limit is exceeded."""
    pass


class InvalidSymbolError(TwelveDataError):
    """Raised when symbol is not found."""
    pass


class TwelveDataClient:
    """Client for Twelve Data API."""

    BASE_URL = "https://api.twelvedata.com"

    def __init__(self, api_key: Optional[str] = None):
        """
        Initialize Twelve Data client.

        Args:
            api_key: Twelve Data API key (defaults to settings)
        """
        self.api_key = api_key or settings.TWELVE_DATA_API_KEY
        if not self.api_key:
            raise ValueError("Twelve Data API key is required")

        self.client = httpx.Client(
            base_url=self.BASE_URL,
            timeout=30.0,
            headers={"User-Agent": "TradingApp/1.0"}
        )

    def _make_request(self, endpoint: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """
        Make HTTP request to Twelve Data API.

        Args:
            endpoint: API endpoint path
            params: Query parameters

        Returns:
            JSON response data

        Raises:
            RateLimitError: If rate limit exceeded
            InvalidSymbolError: If symbol not found
            TwelveDataError: For other API errors
        """
        # Add API key to params
        params["apikey"] = self.api_key

        try:
            logger.debug(f"Twelve Data API request: {endpoint} with params: {params}")
            response = self.client.get(endpoint, params=params)
            response.raise_for_status()

            data = response.json()

            # Check for API errors
            if "status" in data and data["status"] == "error":
                error_msg = data.get("message", "Unknown error")

                if "rate limit" in error_msg.lower():
                    logger.error(f"Rate limit exceeded: {error_msg}")
                    raise RateLimitError(error_msg)

                if "not found" in error_msg.lower() or "invalid symbol" in error_msg.lower():
                    logger.warning(f"Invalid symbol: {error_msg}")
                    raise InvalidSymbolError(error_msg)

                logger.error(f"Twelve Data API error: {error_msg}")
                raise TwelveDataError(error_msg)

            logger.info(f"Twelve Data API request successful: {endpoint}")
            return data

        except httpx.HTTPStatusError as e:
            if e.response.status_code == 429:
                raise RateLimitError("Rate limit exceeded")
            logger.error(f"HTTP error: {e}")
            raise TwelveDataError(f"HTTP error: {e}")

        except httpx.RequestError as e:
            logger.error(f"Network error: {e}")
            raise TwelveDataError(f"Network error: {e}")

    def get_time_series(
        self,
        symbol: str,
        interval: str = "1day",
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        outputsize: int = 365
    ) -> List[Dict[str, Any]]:
        """
        Get historical OHLCV time series data.

        Args:
            symbol: Stock symbol (e.g., 'AAPL')
            interval: Time interval ('1min', '5min', '1day', etc.)
            start_date: Start date for data
            end_date: End date for data
            outputsize: Number of data points (max 5000)

        Returns:
            List of OHLCV data points

        Example response format:
        [
            {
                "datetime": "2024-01-15",
                "open": "150.25",
                "high": "152.10",
                "low": "149.80",
                "close": "151.50",
                "volume": "50000000"
            },
            ...
        ]
        """
        params = {
            "symbol": symbol.upper(),
            "interval": interval,
            "outputsize": outputsize,
            "format": "JSON"
        }

        if start_date:
            params["start_date"] = start_date.strftime("%Y-%m-%d")
        if end_date:
            params["end_date"] = end_date.strftime("%Y-%m-%d")

        data = self._make_request("/time_series", params)

        # Extract values array
        values = data.get("values", [])

        logger.info(f"Fetched {len(values)} data points for {symbol}")
        return values

    def get_quote(self, symbol: str) -> Dict[str, Any]:
        """
        Get real-time quote for a symbol.

        Args:
            symbol: Stock symbol (e.g., 'AAPL')

        Returns:
            Quote data with current price

        Example response:
        {
            "symbol": "AAPL",
            "name": "Apple Inc",
            "exchange": "NASDAQ",
            "currency": "USD",
            "datetime": "2024-01-15 16:00:00",
            "timestamp": 1705348800,
            "open": "150.25",
            "high": "152.10",
            "low": "149.80",
            "close": "151.50",
            "volume": "50000000",
            "previous_close": "150.00",
            "change": "1.50",
            "percent_change": "1.00",
            "is_market_open": false
        }
        """
        params = {"symbol": symbol.upper()}
        data = self._make_request("/quote", params)

        logger.info(f"Fetched quote for {symbol}: ${data.get('close', 'N/A')}")
        return data

    def get_stock_info(self, symbol: str) -> Dict[str, Any]:
        """
        Get basic stock information.

        Args:
            symbol: Stock symbol

        Returns:
            Stock metadata (name, exchange, currency, etc.)
        """
        params = {"symbol": symbol.upper()}
        data = self._make_request("/quote", params)

        return {
            "symbol": data.get("symbol"),
            "name": data.get("name"),
            "exchange": data.get("exchange"),
            "currency": data.get("currency", "USD"),
            "type": data.get("type", "Common Stock")
        }

    def __del__(self):
        """Close HTTP client on cleanup."""
        if hasattr(self, 'client'):
            self.client.close()
