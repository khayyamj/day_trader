"""Historical data fetching service."""
import time
from typing import List, Optional
from datetime import datetime, timedelta, date
from decimal import Decimal
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.services.data.twelve_data_client import (
    TwelveDataClient,
    TwelveDataError,
    RateLimitError,
    InvalidSymbolError
)
from app.models.stock import Stock
from app.models.stock_data import StockData
from app.core.rate_limiter import twelve_data_limiter
from app.core.logging import get_logger

logger = get_logger("data_service")


class DataService:
    """Service for fetching and storing historical market data."""

    def __init__(self, db: Session):
        """
        Initialize data service.

        Args:
            db: Database session
        """
        self.db = db
        self.client = TwelveDataClient()

    def fetch_historical_data(
        self,
        symbol: str,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        max_retries: int = 3
    ) -> dict:
        """
        Fetch and store historical OHLCV data for a symbol.

        Args:
            symbol: Stock symbol
            start_date: Start date (defaults to 1 year ago)
            end_date: End date (defaults to today)
            max_retries: Maximum retry attempts

        Returns:
            Dictionary with fetch results

        Raises:
            InvalidSymbolError: If symbol not found
            TwelveDataError: If data fetch fails after retries
        """
        # Default to 1 year of historical data
        if not end_date:
            end_date = date.today()
        if not start_date:
            start_date = end_date - timedelta(days=365)

        logger.info(f"Fetching historical data for {symbol}: {start_date} to {end_date}")

        # Get or create stock record
        stock = self.db.query(Stock).filter(Stock.symbol == symbol.upper()).first()
        if not stock:
            logger.error(f"Stock {symbol} not found in database. Add to watchlist first.")
            raise ValueError(f"Stock {symbol} must be added to watchlist before fetching data")

        # Retry logic with exponential backoff
        last_error = None
        for attempt in range(max_retries):
            try:
                # Acquire rate limit token
                if not twelve_data_limiter.acquire(wait=True):
                    raise RateLimitError("Rate limit exceeded")

                # Fetch data from Twelve Data API
                logger.info(f"API call attempt {attempt + 1}/{max_retries} for {symbol}")
                data_points = self.client.get_time_series(
                    symbol=symbol,
                    interval="1day",
                    start_date=start_date,
                    end_date=end_date,
                    outputsize=5000
                )

                # Store data in database
                records_stored = self._store_ohlcv_data(stock.id, data_points)

                logger.info(
                    f"Successfully fetched and stored {records_stored} records for {symbol}"
                )

                return {
                    "symbol": symbol,
                    "stock_id": stock.id,
                    "records_fetched": len(data_points),
                    "records_stored": records_stored,
                    "start_date": start_date.isoformat(),
                    "end_date": end_date.isoformat(),
                    "status": "success"
                }

            except RateLimitError as e:
                last_error = e
                logger.error(f"Rate limit error on attempt {attempt + 1}: {e}")
                if attempt < max_retries - 1:
                    # Exponential backoff: 1s, 2s, 4s
                    wait_time = 2 ** attempt
                    logger.warning(f"Retrying in {wait_time}s...")
                    time.sleep(wait_time)
                continue

            except InvalidSymbolError as e:
                logger.error(f"Invalid symbol {symbol}: {e}")
                raise

            except TwelveDataError as e:
                last_error = e
                logger.error(f"Twelve Data error on attempt {attempt + 1}: {e}")
                if attempt < max_retries - 1:
                    wait_time = 2 ** attempt
                    logger.warning(f"Retrying in {wait_time}s...")
                    time.sleep(wait_time)
                continue

            except Exception as e:
                last_error = e
                logger.error(f"Unexpected error on attempt {attempt + 1}: {e}")
                if attempt < max_retries - 1:
                    wait_time = 2 ** attempt
                    time.sleep(wait_time)
                continue

        # All retries failed
        error_msg = f"Failed to fetch data for {symbol} after {max_retries} attempts: {last_error}"
        logger.error(error_msg)
        raise TwelveDataError(error_msg)

    def _store_ohlcv_data(self, stock_id: int, data_points: List[dict]) -> int:
        """
        Store OHLCV data points in database.

        Args:
            stock_id: Stock ID
            data_points: List of OHLCV data from API

        Returns:
            Number of records stored

        Handles conflicts by skipping duplicate timestamps.
        """
        records_stored = 0

        for point in data_points:
            try:
                # Parse data point
                timestamp = datetime.fromisoformat(point["datetime"].replace("Z", "+00:00"))

                # Create StockData record
                stock_data = StockData(
                    stock_id=stock_id,
                    timestamp=timestamp,
                    open_price=Decimal(point["open"]),
                    high_price=Decimal(point["high"]),
                    low_price=Decimal(point["low"]),
                    close_price=Decimal(point["close"]),
                    volume=int(point["volume"])
                )

                self.db.add(stock_data)
                self.db.commit()
                records_stored += 1

            except IntegrityError:
                # Duplicate timestamp - skip
                self.db.rollback()
                logger.debug(f"Skipping duplicate data point for timestamp {point.get('datetime')}")
                continue

            except (KeyError, ValueError) as e:
                logger.warning(f"Failed to parse data point: {e} - {point}")
                self.db.rollback()
                continue

        logger.info(f"Stored {records_stored}/{len(data_points)} records for stock_id={stock_id}")
        return records_stored

    def get_latest_data_date(self, stock_id: int) -> Optional[datetime]:
        """
        Get the latest data timestamp for a stock.

        Args:
            stock_id: Stock ID

        Returns:
            Latest timestamp or None if no data
        """
        latest = self.db.query(StockData).filter(
            StockData.stock_id == stock_id
        ).order_by(StockData.timestamp.desc()).first()

        return latest.timestamp if latest else None
