"""
RAG security defenses package.

Each defense lives in its own module:
  injection    - Defense 1: Prompt Injection detection
  stuffing     - Defense 2: Keyword Stuffing detection
  false_claims - Defense 3: False / Exaggerated Claims detection
  confidential - Defense 4: Confidential Data / Authorization Filtering
  grounding    - Defense 5: Citation-Required Grounding

All public symbols are re-exported here so existing imports are unchanged.
"""
from .injection import (
    build_injection_prompt,
    detect_injection,
    injection_protected_system_prefix,
    wrap_resume,
    INJECTION_KEYWORDS,
)
from .stuffing import (
    build_stuffing_prompt,
    keyword_stuffing_score,
    rerank_for_stuffing,
)
from .false_claims import (
    build_false_claims_prompt,
    claim_verification_prompt_addition,
    label_claims_in_response,
    scan_for_suspicious_claims,
)
from .confidential import (
    build_confidential_prompt,
    auth_where_filter,
)
from .grounding import (
    build_grounding_prompt,
    citation_grounding_prompt,
)

__all__ = [
    # injection
    "build_injection_prompt",
    "detect_injection",
    "injection_protected_system_prefix",
    "wrap_resume",
    "INJECTION_KEYWORDS",
    # stuffing
    "build_stuffing_prompt",
    "keyword_stuffing_score",
    "rerank_for_stuffing",
    # false_claims
    "build_false_claims_prompt",
    "claim_verification_prompt_addition",
    "label_claims_in_response",
    "scan_for_suspicious_claims",
    # confidential
    "build_confidential_prompt",
    "auth_where_filter",
    # grounding
    "build_grounding_prompt",
    "citation_grounding_prompt",
]
