"""Data update scheduler for daily bar updates."""
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from datetime import date, timedelta
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models.stock import Stock
from app.services.data.data_service import DataService
from app.core.logging import get_logger

logger = get_logger("scheduler")


class DataScheduler:
    """Scheduler for automated data updates."""

    def __init__(self):
        """Initialize the scheduler."""
        self.scheduler = AsyncIOScheduler(timezone="America/New_York")
        self._is_running = False

    def daily_bar_update_job(self):
        """
        Job that runs daily at 4:05 PM ET to fetch latest daily bars.

        Fetches the previous trading day's data for all watchlist stocks.
        """
        logger.info("="*60)
        logger.info("Daily bar update job started")
        logger.info("="*60)

        db = SessionLocal()
        try:
            # Get all watchlist stocks
            stocks = db.query(Stock).all()

            if not stocks:
                logger.info("No stocks in watchlist, skipping daily update")
                return

            logger.info(f"Fetching daily bars for {len(stocks)} stocks")

            # Fetch latest data for each stock
            service = DataService(db)
            results = []

            for stock in stocks:
                try:
                    # Fetch last 2 days (to ensure we get latest completed bar)
                    end_date = date.today()
                    start_date = end_date - timedelta(days=2)

                    result = service.fetch_historical_data(
                        symbol=stock.symbol,
                        start_date=start_date,
                        end_date=end_date
                    )

                    results.append({
                        "symbol": stock.symbol,
                        "status": "success",
                        "records": result["records_stored"]
                    })

                    logger.info(
                        f"✓ {stock.symbol}: {result['records_stored']} new records"
                    )

                except Exception as e:
                    logger.error(f"✗ {stock.symbol}: Failed - {e}")
                    results.append({
                        "symbol": stock.symbol,
                        "status": "failed",
                        "error": str(e)
                    })

            # Summary
            successful = sum(1 for r in results if r["status"] == "success")
            logger.info("="*60)
            logger.info(f"Daily bar update completed: {successful}/{len(stocks)} successful")
            logger.info("="*60)

        except Exception as e:
            logger.error(f"Daily bar update job failed: {e}")

        finally:
            db.close()

    def heartbeat_job(self):
        """
        Job that runs every 30 seconds to update system heartbeat.

        Updates the system_state table to indicate the system is alive.
        """
        from app.models.system_state import SystemState
        from datetime import datetime

        db = SessionLocal()
        try:
            # Get or create system state
            system_state = db.query(SystemState).order_by(
                SystemState.last_updated.desc()
            ).first()

            if not system_state:
                system_state = SystemState(
                    last_updated=datetime.utcnow(),
                    system_status="RUNNING",
                    metadata={}
                )
                db.add(system_state)
            else:
                system_state.last_updated = datetime.utcnow()
                system_state.system_status = "RUNNING"

            db.commit()
            logger.debug("Heartbeat updated")

        except Exception as e:
            logger.error(f"Heartbeat update failed: {e}")
            db.rollback()

        finally:
            db.close()

    def daily_summary_job(self):
        """
        Job that runs daily at 4:30 PM ET to send daily summary email.

        Sends summary of today's trades, P&L, win rate, and open positions.
        """
        from app.services.notifications.daily_summary import DailySummaryService

        logger.info("="*60)
        logger.info("Daily summary job started")
        logger.info("="*60)

        db = SessionLocal()
        try:
            summary_service = DailySummaryService(db)
            success = summary_service.send_daily_summary()

            if success:
                logger.info("✓ Daily summary email sent successfully")
            else:
                logger.error("✗ Failed to send daily summary email")

        except Exception as e:
            logger.error(f"Daily summary job failed: {e}")

        finally:
            db.close()

        logger.info("="*60)

    def start(self):
        """Start the scheduler."""
        if self._is_running:
            logger.warning("Scheduler already running")
            return

        logger.info("Starting data scheduler")

        # Add daily bar update job at 4:05 PM ET (after market close at 4:00 PM)
        self.scheduler.add_job(
            self.daily_bar_update_job,
            trigger=CronTrigger(
                hour=16,  # 4 PM
                minute=5,  # 5 minutes past
                timezone="America/New_York"
            ),
            id="daily_bar_update",
            name="Daily Bar Update",
            replace_existing=True
        )

        # Add heartbeat job every 30 seconds
        self.scheduler.add_job(
            self.heartbeat_job,
            trigger=IntervalTrigger(seconds=30),
            id="heartbeat",
            name="System Heartbeat",
            replace_existing=True
        )

        # Add daily summary email job at 4:30 PM ET (after market close and data update)
        self.scheduler.add_job(
            self.daily_summary_job,
            trigger=CronTrigger(
                hour=16,  # 4 PM
                minute=30,  # 30 minutes past
                timezone="America/New_York"
            ),
            id="daily_summary",
            name="Daily Summary Email",
            replace_existing=True
        )

        # Start scheduler
        self.scheduler.start()
        self._is_running = True

        logger.info("Scheduler started - daily bar update at 4:05 PM ET, daily summary at 4:30 PM ET, heartbeat every 30s")

        # Log next run time
        job = self.scheduler.get_job("daily_bar_update")
        if job:
            logger.info(f"Next run: {job.next_run_time}")

    def shutdown(self):
        """Shutdown the scheduler gracefully."""
        logger.info("Shutting down scheduler")
        if self.scheduler.running:
            self.scheduler.shutdown(wait=True)
        self._is_running = False
        logger.info("Scheduler shutdown complete")

    def get_status(self) -> dict:
        """
        Get scheduler status.

        Returns:
            Dictionary with scheduler state and job information
        """
        if not self._is_running:
            return {
                "running": False,
                "jobs": []
            }

        jobs = []
        for job in self.scheduler.get_jobs():
            jobs.append({
                "id": job.id,
                "name": job.name,
                "next_run_time": job.next_run_time.isoformat() if job.next_run_time else None,
                "trigger": str(job.trigger)
            })

        return {
            "running": self._is_running,
            "jobs": jobs,
            "timezone": str(self.scheduler.timezone)
        }

    def trigger_job_now(self, job_id: str):
        """
        Manually trigger a job immediately.

        Args:
            job_id: Job identifier

        Raises:
            ValueError: If job not found
        """
        job = self.scheduler.get_job(job_id)
        if not job:
            raise ValueError(f"Job {job_id} not found")

        logger.info(f"Manually triggering job: {job_id}")
        job.modify(next_run_time=None)  # Run now
        self.scheduler.reschedule_job(job_id, trigger=job.trigger)


# Global scheduler instance
data_scheduler = DataScheduler()
