"""Real-time price streaming service."""
import asyncio
import json
from typing import Dict, List, Set
from datetime import datetime
from fastapi import WebSocket
from sqlalchemy.orm import Session

from app.services.data.twelve_data_client import TwelveDataClient, TwelveDataError
from app.models.stock import Stock
from app.core.logging import get_logger
from app.core.rate_limiter import twelve_data_limiter

logger = get_logger("realtime_service")


class ConnectionManager:
    """Manages WebSocket connections for price streaming."""

    def __init__(self):
        """Initialize connection manager."""
        self.active_connections: Set[WebSocket] = set()

    async def connect(self, websocket: WebSocket):
        """Accept a new WebSocket connection."""
        await websocket.accept()
        self.active_connections.add(websocket)
        logger.info(f"New WebSocket connection. Total: {len(self.active_connections)}")

    def disconnect(self, websocket: WebSocket):
        """Remove a WebSocket connection."""
        self.active_connections.discard(websocket)
        logger.info(f"WebSocket disconnected. Total: {len(self.active_connections)}")

    async def broadcast(self, message: dict):
        """
        Broadcast message to all connected clients.

        Args:
            message: Dictionary to send as JSON
        """
        if not self.active_connections:
            return

        disconnected = set()

        for connection in self.active_connections:
            try:
                await connection.send_json(message)
            except Exception as e:
                logger.warning(f"Failed to send to client: {e}")
                disconnected.add(connection)

        # Clean up failed connections
        for conn in disconnected:
            self.disconnect(conn)

    async def send_personal(self, websocket: WebSocket, message: dict):
        """
        Send message to specific client.

        Args:
            websocket: Target WebSocket connection
            message: Dictionary to send as JSON
        """
        try:
            await websocket.send_json(message)
        except Exception as e:
            logger.error(f"Failed to send personal message: {e}")
            self.disconnect(websocket)


# Global connection manager instance
connection_manager = ConnectionManager()


class RealtimeService:
    """Service for real-time price streaming."""

    def __init__(self, db: Session):
        """
        Initialize realtime service.

        Args:
            db: Database session
        """
        self.db = db
        self.client = TwelveDataClient()
        self._price_cache: Dict[str, dict] = {}
        self._is_running = False

    async def get_realtime_prices(self, symbols: List[str]) -> Dict[str, dict]:
        """
        Get current prices for a list of symbols.

        Args:
            symbols: List of stock symbols

        Returns:
            Dictionary mapping symbol to quote data
        """
        prices = {}

        for symbol in symbols:
            try:
                # Check cache first
                if symbol in self._price_cache:
                    cached = self._price_cache[symbol]
                    # Use cached data if less than 30 seconds old
                    if (datetime.now() - cached["cached_at"]).total_seconds() < 30:
                        prices[symbol] = cached["data"]
                        continue

                # Acquire rate limit token
                if not await twelve_data_limiter.acquire_async(wait=False):
                    logger.warning(f"Rate limit hit, using cached data for {symbol}")
                    if symbol in self._price_cache:
                        prices[symbol] = self._price_cache[symbol]["data"]
                    continue

                # Fetch fresh quote
                quote = self.client.get_quote(symbol)

                # Cache the result
                self._price_cache[symbol] = {
                    "data": quote,
                    "cached_at": datetime.now()
                }

                prices[symbol] = quote

            except TwelveDataError as e:
                logger.error(f"Failed to fetch quote for {symbol}: {e}")
                # Use cached data if available
                if symbol in self._price_cache:
                    prices[symbol] = self._price_cache[symbol]["data"]

        return prices

    async def start_price_streaming(self):
        """
        Start background task to poll prices and broadcast via WebSocket.

        Polls every 30 seconds and broadcasts to all connected clients.
        """
        if self._is_running:
            logger.warning("Price streaming already running")
            return

        self._is_running = True
        logger.info("Starting price streaming service")

        while self._is_running:
            try:
                # Get all watchlist stocks
                stocks = self.db.query(Stock).all()
                symbols = [stock.symbol for stock in stocks]

                if not symbols:
                    logger.debug("No stocks in watchlist, skipping poll")
                    await asyncio.sleep(30)
                    continue

                # Fetch prices
                prices = await self.get_realtime_prices(symbols)

                if prices:
                    # Broadcast to WebSocket clients
                    message = {
                        "type": "price_update",
                        "timestamp": datetime.utcnow().isoformat(),
                        "prices": prices
                    }
                    await connection_manager.broadcast(message)
                    logger.debug(f"Broadcasted prices for {len(prices)} symbols")

            except Exception as e:
                logger.error(f"Error in price streaming loop: {e}")

            # Wait 30 seconds before next poll
            await asyncio.sleep(30)

    def stop_price_streaming(self):
        """Stop the price streaming background task."""
        logger.info("Stopping price streaming service")
        self._is_running = False
