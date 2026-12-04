"""Market hours detection for US stock markets."""
from datetime import datetime, time, timedelta
from typing import Tuple, Optional
import pytz
from app.core.logging import get_logger

logger = get_logger("market_hours")

# US Eastern Time
ET = pytz.timezone("America/New_York")

# Market hours (ET)
MARKET_OPEN_TIME = time(9, 30)  # 9:30 AM
MARKET_CLOSE_TIME = time(16, 0)  # 4:00 PM
PRE_MARKET_START = time(4, 0)   # 4:00 AM
AFTER_HOURS_END = time(20, 0)    # 8:00 PM

# US Market Holidays 2025 (simplified list - expand as needed)
US_MARKET_HOLIDAYS_2025 = [
    datetime(2025, 1, 1),   # New Year's Day
    datetime(2025, 1, 20),  # Martin Luther King Jr. Day
    datetime(2025, 2, 17),  # Presidents' Day
    datetime(2025, 4, 18),  # Good Friday
    datetime(2025, 5, 26),  # Memorial Day
    datetime(2025, 6, 19),  # Juneteenth
    datetime(2025, 7, 4),   # Independence Day
    datetime(2025, 9, 1),   # Labor Day
    datetime(2025, 11, 27), # Thanksgiving
    datetime(2025, 12, 25), # Christmas
]


def get_current_et_time() -> datetime:
    """
    Get current time in US Eastern Time.

    Returns:
        Current datetime in ET timezone
    """
    return datetime.now(ET)


def is_weekday(dt: Optional[datetime] = None) -> bool:
    """
    Check if given datetime is a weekday (Monday-Friday).

    Args:
        dt: Datetime to check (defaults to now)

    Returns:
        True if weekday, False if weekend
    """
    if dt is None:
        dt = get_current_et_time()
    return dt.weekday() < 5  # Monday=0, Friday=4


def is_market_holiday(dt: Optional[datetime] = None) -> bool:
    """
    Check if given date is a US market holiday.

    Args:
        dt: Datetime to check (defaults to now)

    Returns:
        True if holiday, False otherwise
    """
    if dt is None:
        dt = get_current_et_time()

    # Check against holiday list (compare dates only, ignore time)
    check_date = dt.date()
    for holiday in US_MARKET_HOLIDAYS_2025:
        if holiday.date() == check_date:
            return True

    return False


def is_market_open(dt: Optional[datetime] = None) -> bool:
    """
    Check if US stock market is currently open.

    Market hours: 9:30 AM - 4:00 PM ET, Monday-Friday, excluding holidays.

    Args:
        dt: Datetime to check (defaults to now)

    Returns:
        True if market is open, False otherwise
    """
    if dt is None:
        dt = get_current_et_time()

    # Check weekday
    if not is_weekday(dt):
        return False

    # Check holiday
    if is_market_holiday(dt):
        return False

    # Check time
    current_time = dt.time()
    return MARKET_OPEN_TIME <= current_time < MARKET_CLOSE_TIME


def is_pre_market(dt: Optional[datetime] = None) -> bool:
    """
    Check if currently in pre-market hours (4:00 AM - 9:30 AM ET).

    Args:
        dt: Datetime to check (defaults to now)

    Returns:
        True if pre-market, False otherwise
    """
    if dt is None:
        dt = get_current_et_time()

    if not is_weekday(dt) or is_market_holiday(dt):
        return False

    current_time = dt.time()
    return PRE_MARKET_START <= current_time < MARKET_OPEN_TIME


def is_after_hours(dt: Optional[datetime] = None) -> bool:
    """
    Check if currently in after-hours trading (4:00 PM - 8:00 PM ET).

    Args:
        dt: Datetime to check (defaults to now)

    Returns:
        True if after-hours, False otherwise
    """
    if dt is None:
        dt = get_current_et_time()

    if not is_weekday(dt) or is_market_holiday(dt):
        return False

    current_time = dt.time()
    return MARKET_CLOSE_TIME <= current_time < AFTER_HOURS_END


def get_market_status(dt: Optional[datetime] = None) -> dict:
    """
    Get comprehensive market status.

    Args:
        dt: Datetime to check (defaults to now)

    Returns:
        Dictionary with market status details
    """
    if dt is None:
        dt = get_current_et_time()

    status = {
        "current_time_et": dt.isoformat(),
        "is_weekday": is_weekday(dt),
        "is_holiday": is_market_holiday(dt),
        "is_market_open": is_market_open(dt),
        "is_pre_market": is_pre_market(dt),
        "is_after_hours": is_after_hours(dt),
    }

    # Add session type
    if status["is_market_open"]:
        status["session"] = "regular"
    elif status["is_pre_market"]:
        status["session"] = "pre_market"
    elif status["is_after_hours"]:
        status["session"] = "after_hours"
    else:
        status["session"] = "closed"

    # Calculate next open/close times
    status["next_open"], status["next_close"] = get_next_market_times(dt)

    return status


def get_next_market_times(dt: Optional[datetime] = None) -> Tuple[Optional[str], Optional[str]]:
    """
    Calculate next market open and close times.

    Args:
        dt: Reference datetime (defaults to now)

    Returns:
        Tuple of (next_open_time, next_close_time) as ISO strings
    """
    if dt is None:
        dt = get_current_et_time()

    # Find next market open
    next_open_dt = dt
    while True:
        # If before market open today and it's a trading day
        if (next_open_dt.time() < MARKET_OPEN_TIME and
            is_weekday(next_open_dt) and
            not is_market_holiday(next_open_dt)):
            next_open = next_open_dt.replace(
                hour=MARKET_OPEN_TIME.hour,
                minute=MARKET_OPEN_TIME.minute,
                second=0
            )
            break
        # Otherwise, try next day
        next_open_dt += timedelta(days=1)
        next_open_dt = next_open_dt.replace(hour=0, minute=0, second=0)

        # Safety: max 10 days ahead
        if (next_open_dt - dt).days > 10:
            return None, None

    # Find next market close
    if is_market_open(dt):
        # Market currently open, close is today
        next_close = dt.replace(
            hour=MARKET_CLOSE_TIME.hour,
            minute=MARKET_CLOSE_TIME.minute,
            second=0
        )
    else:
        # Use the same day as next open
        next_close = next_open.replace(
            hour=MARKET_CLOSE_TIME.hour,
            minute=MARKET_CLOSE_TIME.minute
        )

    return next_open.isoformat(), next_close.isoformat()
