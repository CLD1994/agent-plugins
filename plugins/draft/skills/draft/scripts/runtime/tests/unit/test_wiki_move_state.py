import unittest
from dataclasses import replace

from draft.wiki_move_state import (
    BacklinkState,
    DestinationState,
    IntentState,
    MoveObservation,
    RecoveryAction,
    RecoveryPlan,
    SourceState,
    classify_recovery,
)


class RecoveryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.snapshot = MoveObservation(
            IntentState.ACCEPTED,
            ".txn/intent",
            "old.md",
            SourceState.BEFORE,
            "new.md",
            DestinationState.PUBLISHED,
            (("updated.md", BacklinkState.AFTER), ("pending.md", BacklinkState.BEFORE)),
        )

    def test_absent_intent_does_nothing(self) -> None:
        actual = classify_recovery(replace(self.snapshot, intent=IntentState.ABSENT))
        self.assertEqual(actual, RecoveryPlan(RecoveryAction.NO_OPERATION))

    def test_invalid_record_is_not_absent(self) -> None:
        actual = classify_recovery(replace(self.snapshot, intent=IntentState.INVALID))
        self.assertEqual(actual, RecoveryPlan(RecoveryAction.BLOCKED, conflicts=(".txn/intent",)))

    def test_live_source_and_blank_destination_publish_before_rewrites(self) -> None:
        actual = classify_recovery(replace(self.snapshot, destination=DestinationState.ABSENT))
        self.assertEqual(actual, RecoveryPlan(RecoveryAction.PUBLISH, ("pending.md",)))

    def test_owned_target_only_resumes_unfinished_backlinks(self) -> None:
        self.assertEqual(
            classify_recovery(self.snapshot), RecoveryPlan(RecoveryAction.RESUME, ("pending.md",))
        )

    def test_new_inbound_and_unknown_content_block_all_effects(self) -> None:
        actual = classify_recovery(
            replace(
                self.snapshot,
                new_inbound_paths=("late.md",),
                backlinks=self.snapshot.backlinks + (("edited.md", BacklinkState.UNKNOWN),),
                unverified_paths=("opaque.md",),
            )
        )
        self.assertEqual(
            actual,
            RecoveryPlan(
                RecoveryAction.BLOCKED,
                conflicts=("edited.md", "late.md", "opaque.md"),
            ),
        )

    def test_same_bytes_without_provenance_are_still_other(self) -> None:
        actual = classify_recovery(replace(self.snapshot, destination=DestinationState.OTHER))
        self.assertEqual(actual, RecoveryPlan(RecoveryAction.BLOCKED, conflicts=("new.md",)))

    def test_removed_source_and_verified_final_state_only_cleanup(self) -> None:
        for state in (DestinationState.PUBLISHED, DestinationState.COMPLETED):
            with self.subTest(state=state):
                actual = classify_recovery(
                    replace(
                        self.snapshot,
                        source=SourceState.MISSING,
                        destination=state,
                        backlinks=(("updated.md", BacklinkState.AFTER),),
                    )
                )
                self.assertEqual(actual, RecoveryPlan(RecoveryAction.CLEANUP))

    def test_removed_source_with_pending_link_blocks(self) -> None:
        actual = classify_recovery(replace(self.snapshot, source=SourceState.MISSING))
        self.assertEqual(actual, RecoveryPlan(RecoveryAction.BLOCKED, conflicts=("pending.md",)))

    def test_completion_receipt_with_present_source_blocks(self) -> None:
        actual = classify_recovery(replace(self.snapshot, destination=DestinationState.COMPLETED))
        self.assertEqual(actual, RecoveryPlan(RecoveryAction.BLOCKED, conflicts=("old.md",)))
