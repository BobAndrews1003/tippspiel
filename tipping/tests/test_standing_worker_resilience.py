from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import (
    call_command,
)
from django.test import TransactionTestCase
from django.test import override_settings
from django.utils import timezone

from tipping.ligapro_sync import LigaProSyncResult
from tipping.models import (
    StandingRebuildJob,
    Tournament,
)
from tipping.standing_jobs import (
    recover_stale_standing_rebuild_jobs,
)


class StandingWorkerResilienceTests(
    TransactionTestCase
):
    def setUp(self):
        self.tournament = (
            Tournament.objects.create(
                name="Worker-Resilience-Turnier",
            )
        )

    def test_only_stale_running_jobs_are_requeued(
        self,
    ):
        now = timezone.now()

        stale_job = (
            StandingRebuildJob.objects.create(
                tournament=self.tournament,
                affected_matchdays=[
                    1,
                ],
                match_ids=[],
                status=(
                    StandingRebuildJob
                    .Status
                    .RUNNING
                ),
                attempts=1,
                started_at=(
                    now
                    - timedelta(hours=2)
                ),
            )
        )

        recent_job = (
            StandingRebuildJob.objects.create(
                tournament=self.tournament,
                affected_matchdays=[
                    2,
                ],
                match_ids=[],
                status=(
                    StandingRebuildJob
                    .Status
                    .RUNNING
                ),
                attempts=1,
                started_at=(
                    now
                    - timedelta(minutes=10)
                ),
            )
        )

        recovered = (
            recover_stale_standing_rebuild_jobs(
                stale_minutes=60,
            )
        )

        self.assertEqual(
            recovered,
            1,
        )

        stale_job.refresh_from_db()
        recent_job.refresh_from_db()

        self.assertEqual(
            stale_job.status,
            StandingRebuildJob.Status.PENDING,
        )

        self.assertIsNone(
            stale_job.started_at
        )

        self.assertEqual(
            stale_job.attempts,
            1,
        )

        self.assertEqual(
            recent_job.status,
            StandingRebuildJob.Status.RUNNING,
        )

    def test_watch_mode_stops_cleanly(
        self,
    ):
        output = StringIO()
        errors = StringIO()

        with patch(
            (
                "tipping.management.commands."
                "process_standing_jobs.sleep"
            ),
            side_effect=KeyboardInterrupt,
        ):
            call_command(
                "process_standing_jobs",
                watch=True,
                limit=1,
                poll_seconds=0.1,
                stale_minutes=60,
                stdout=output,
                stderr=errors,
            )

        self.assertIn(
            "Standing-Worker läuft",
            output.getvalue(),
        )

        self.assertIn(
            "Standing-Worker beendet",
            output.getvalue(),
        )

    @override_settings(LIGAPRO_SCHEDULE_SYNC_ENABLED=True, LIGAPRO_SYNC_ENABLED=False)
    def test_worker_checks_confirmed_kickoffs_with_live_sync_disabled(self):
        worker = "tipping.management.commands.process_standing_jobs"
        with (
            patch(f"{worker}.sync_ligapro_matches", return_value=LigaProSyncResult()) as sync,
            patch(f"{worker}.next_ligapro_sync_delay") as live_delay,
            patch(f"{worker}.sleep", side_effect=KeyboardInterrupt),
        ):
            call_command(
                "process_standing_jobs", watch=True, limit=1, poll_seconds=0.1,
                stdout=StringIO(), stderr=StringIO(),
            )
        sync.assert_called_once_with(apply=True, kickoff_only=True)
        live_delay.assert_not_called()

    @override_settings(
        TIP_REMINDERS_ENABLED=True,
        TIP_REMINDER_POLL_SECONDS=300,
    )
    def test_watch_mode_checks_tip_reminders(self):
        output = StringIO()
        errors = StringIO()

        with patch(
            (
                "tipping.management.commands."
                "process_standing_jobs."
                "send_due_tip_reminders"
            )
        ) as send_reminders:
            send_reminders.return_value.recipients = 0
            send_reminders.return_value.failures = 0

            with patch(
                (
                    "tipping.management.commands."
                    "process_standing_jobs.sleep"
                ),
                side_effect=KeyboardInterrupt,
            ):
                call_command(
                    "process_standing_jobs",
                    watch=True,
                    limit=1,
                    poll_seconds=0.1,
                    stale_minutes=60,
                    stdout=output,
                    stderr=errors,
                )

        send_reminders.assert_called_once_with()

    @override_settings(
        ACCOUNT_RETENTION_NOTICES_ENABLED=True,
        ACCOUNT_RETENTION_NOTICE_POLL_SECONDS=86400,
    )
    def test_watch_mode_checks_account_retention_notices(self):
        output = StringIO()
        errors = StringIO()

        with patch(
            (
                "tipping.management.commands."
                "process_standing_jobs."
                "send_due_account_retention_notices"
            )
        ) as send_notices:
            send_notices.return_value.sent = 0
            send_notices.return_value.failures = 0

            with patch(
                (
                    "tipping.management.commands."
                    "process_standing_jobs.sleep"
                ),
                side_effect=KeyboardInterrupt,
            ):
                call_command(
                    "process_standing_jobs",
                    watch=True,
                    limit=1,
                    poll_seconds=0.1,
                    stale_minutes=60,
                    stdout=output,
                    stderr=errors,
                )

        send_notices.assert_called_once_with(
            dry_run=False,
        )
