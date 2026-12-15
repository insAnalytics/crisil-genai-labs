"""Custom NeMo Guardrails actions. NeMo loads this file automatically from the config folder.

They reuse Module 6's own PII masker (m6_security/controls.py), so the patterns are defined once.
"""
from nemoguardrails.actions import action

from m6_security import controls

# NeMo imports this file under its own module name, so keep the masker on controls: one vault per process,
# shared with the demo script (which prints what was masked).
if not hasattr(controls, "nemo_masker"):
    controls.nemo_masker = controls.PIIMasker()
_masker = controls.nemo_masker


@action(name="mask_pii")
async def mask_pii(text: str = "") -> str:
    return _masker.mask(text or "")


@action(name="unmask_pii")
async def unmask_pii(text: str = "") -> str:
    return _masker.unmask(text or "")


def vault() -> dict:
    """For the demo printout: which values were replaced by which tokens."""
    return dict(_masker.vault)
