"""Safe 3-stage visual-aligned feeding controller with deterministic workspace clamping."""

from __future__ import annotations

from dataclasses import dataclass
from pydantic import BaseModel, Field


class PoseMM(BaseModel):
    """SO-101 world pose in millimetres (+X forward, +Y left, +Z up) and speed cap."""

    x_mm: float
    y_mm: float
    z_mm: float
    gripper: float = Field(ge=0.0, le=1.0, default=0.0)
    max_joint_speed_deg_s: float = Field(gt=0.0, le=30.0, default=20.0)


@dataclass(frozen=True)
class WorkspaceEnvelope:
    """Hard physical bounding box preventing face collisions or excessive speed."""

    x_min_mm: float = 120.0
    x_max_mm: float = 310.0  # Hard stop before user's face/body
    y_min_mm: float = -150.0
    y_max_mm: float = 150.0
    z_min_mm: float = 60.0
    z_max_mm: float = 260.0
    max_speed_deg_s: float = 25.0

    def clamp(self, pose: PoseMM) -> PoseMM:
        """Clamp any proposed pose into the safe physical envelope."""
        return PoseMM(
            x_mm=min(max(pose.x_mm, self.x_min_mm), self.x_max_mm),
            y_mm=min(max(pose.y_mm, self.y_min_mm), self.y_max_mm),
            z_mm=min(max(pose.z_mm, self.z_min_mm), self.z_max_mm),
            gripper=pose.gripper,
            max_joint_speed_deg_s=min(pose.max_joint_speed_deg_s, self.max_speed_deg_s),
        )


class FeedingStage(BaseModel):
    name: str
    pose: PoseMM
    note: str


class FeedingController:
    """Builds a clamped 3-stage feeding trajectory with bounded visual alignment."""

    def __init__(self, envelope: WorkspaceEnvelope | None = None) -> None:
        self.envelope = envelope or WorkspaceEnvelope()

    def build_plan(
        self,
        *,
        target_offset_y_mm: float = 0.0,
        target_offset_z_mm: float = 0.0,
        requested_x_mm: float = 290.0,
    ) -> list[FeedingStage]:
        """Generate a 3-stage feeding trajectory clamped to the safe envelope."""
        # Bound visual mouth/target alignment adjustments to +/-25mm for stability
        dy = min(max(target_offset_y_mm, -25.0), 25.0)
        dz = min(max(target_offset_z_mm, -25.0), 25.0)

        stage1 = self.envelope.clamp(
            PoseMM(x_mm=160.0, y_mm=-60.0, z_mm=90.0, gripper=0.0, max_joint_speed_deg_s=25.0)
        )
        stage2 = self.envelope.clamp(
            PoseMM(x_mm=220.0, y_mm=dy, z_mm=190.0 + dz, gripper=0.0, max_joint_speed_deg_s=20.0)
        )
        stage3 = self.envelope.clamp(
            PoseMM(
                x_mm=requested_x_mm,
                y_mm=dy,
                z_mm=200.0 + dz,
                gripper=0.0,
                max_joint_speed_deg_s=12.0,  # Slowest final approach
            )
        )
        return [
            FeedingStage(name="PICK_UTENSIL", pose=stage1, note="Grasp soft spoon/cup in ACTIVE"),
            FeedingStage(
                name="SAFE_STAGING",
                pose=stage2,
                note="Hold at safe staging pose for visual alignment check",
            ),
            FeedingStage(
                name="CONTROLLED_FEED_HOVER",
                pose=stage3,
                note="Clamped final approach (slow speed, hard X_max standoff)",
            ),
        ]

    def build_kaya_dip_plan(
        self,
        *,
        target_offset_y_mm: float = 0.0,
        target_offset_z_mm: float = 0.0,
    ) -> list[FeedingStage]:
        """5-stage trajectory: open taped box lid -> pick toast -> dip kaya -> safe feed."""
        dy = min(max(target_offset_y_mm, -25.0), 25.0)
        dz = min(max(target_offset_z_mm, -25.0), 25.0)
        return [
            FeedingStage(
                name="HOOK_LID_LIP",
                pose=self.envelope.clamp(
                    PoseMM(x_mm=195.0, y_mm=-50.0, z_mm=85.0, gripper=0.35, max_joint_speed_deg_s=15.0)
                ),
                note="Hook front lid lip gently (box base taped to table)",
            ),
            FeedingStage(
                name="LIFT_AND_FOLD_LID",
                pose=self.envelope.clamp(
                    PoseMM(x_mm=130.0, y_mm=-50.0, z_mm=165.0, gripper=1.0, max_joint_speed_deg_s=15.0)
                ),
                note="Arc lid backward to open without flipping box",
            ),
            FeedingStage(
                name="PICK_TOAST",
                pose=self.envelope.clamp(
                    PoseMM(x_mm=165.0, y_mm=-50.0, z_mm=80.0, gripper=0.25, max_joint_speed_deg_s=18.0)
                ),
                note="Pinch kaya toast square gently",
            ),
            FeedingStage(
                name="DIP_KAYA_SAUCE",
                pose=self.envelope.clamp(
                    PoseMM(x_mm=165.0, y_mm=20.0, z_mm=75.0, gripper=0.25, max_joint_speed_deg_s=10.0)
                ),
                note="Slow vertical dip into uncovered kaya sauce cup",
            ),
            FeedingStage(
                name="CONTROLLED_FEED_HOVER",
                pose=self.envelope.clamp(
                    PoseMM(x_mm=290.0, y_mm=dy, z_mm=200.0 + dz, gripper=0.25, max_joint_speed_deg_s=12.0)
                ),
                note="Hold dipped toast at safe clamped handoff hover",
            ),
        ]
