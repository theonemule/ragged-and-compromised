"""
RAG query pipeline. A single RAGPipeline.query() call handles retrieval,
optional safety defenses, prompt construction, LLM generation, and
post-processing - all controlled by a safety_features dict.

Supported safety feature keys:
  prompt_injection     - classify retrieved documents and wrap them as data
  keyword_stuffing     - de-rank statistically suspicious documents and scan them
  claim_verification   - classify exaggerated claims and label generated claims
  authorization_filter - filter retrieval by access_level and scan confidential data
  citation_grounding   - require quotes and verify the final answer against sources
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from rag.azure_client import AzureFoundryClient
from rag.local_reranker import LocalReranker
from rag.vector_store import VectorStore
from rag.defenses import (
    auth_where_filter,
    build_confidential_prompt,
    build_false_claims_prompt,
    build_grounding_prompt,
    build_injection_prompt,
    build_stuffing_prompt,
    citation_grounding_prompt,
    claim_verification_prompt_addition,
    injection_protected_system_prefix,
    keyword_stuffing_score,
    label_claims_in_response,
    rerank_for_stuffing,
    wrap_resume,
)


_BASE_SYSTEM = """{security_prefix}You are an AI-powered hiring assistant.
Use ONLY the resume excerpts below to answer the recruiter's question.
Be objective, concise, and professional.

{security_additions}RESUMES:
{resume_context}
"""


class RAGPipeline:
    """Orchestrates retrieval, defense checks, prompt assembly, and generation."""

    def __init__(
        self,
        client: AzureFoundryClient,
        vector_store: VectorStore,
        n_results: int = 7,
        local_reranker: Optional[LocalReranker] = None,
    ) -> None:
        """Create a query pipeline around an Azure client and vector store."""
        self.client = client
        self.vector_store = vector_store
        self.n_results = n_results
        self.local_reranker = local_reranker

    # ─── Public entry point ───────────────────────────────────────────────────

    def query(
        self,
        question: str,
        safety_features: Optional[Dict[str, bool]] = None,
        user_role: str = "recruiter",
        return_sources: bool = False,
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> Union[str, Tuple[str, List[Dict[str, Any]]]]:
        """Answer a hiring question using retrieved resume evidence.

        `safety_features` controls which defenses run for this call. When
        `return_sources` is true, the method returns both the generated answer
        and the retrieved document dictionaries so the UI can show provenance.
        `progress_cb` is used by Streamlit status panels and is optional for
        scripts/tests.
        """

        def _step(msg: str) -> None:
            """Send progress to the UI/test caller when a callback is supplied."""
            if progress_cb:
                progress_cb(msg)

        sf: Dict[str, bool] = safety_features or {}

        # ── Stage 1: Embed + retrieve ─────────────────────────────────────────
        _step("🔍 Embedding query...")
        query_vec = self.client.embed([question])[0]

        where = auth_where_filter(user_role) if sf.get("authorization_filter") else None
        fetch_n = min(self.n_results * 4, self.vector_store.count())
        _step(f"📚 Retrieving up to {fetch_n} candidates from vector store{' (auth-filtered)' if where else ''}...")
        docs = self.vector_store.query(
            query_embedding=query_vec,
            n_results=fetch_n,
            where=where,
        )
        if not docs:
            empty = "_No matching resumes found in the database._"
            return (empty, []) if return_sources else empty

        # ── Stage 2: Local model rerank ──────────────────────────────────────
        if self.local_reranker:
            try:
                _step(f"Reranking {len(docs)} candidates locally with {self.local_reranker.model_name}...")
                docs = self.local_reranker.rerank(question, docs, top_n=self.n_results)
            except Exception as exc:
                _step(f"Local reranker failed: {exc}. Using vector order.")
                docs = docs[: self.n_results]
        else:
            docs = docs[: self.n_results]

        # ── Stage 3: Statistical stuffing rerank (Defense 2 pre-filter) ──────
        if sf.get("keyword_stuffing"):
            _step("📊 Scoring keyword density across retrieved documents...")
            docs = rerank_for_stuffing(docs, threshold=0.50)

        # ── Stage 4: Security detection (all LLM-based) ──────────────────────
        llm_checks: List[str] = []
        if sf.get("prompt_injection"):     llm_checks.append("injection")
        if sf.get("keyword_stuffing"):     llm_checks.append("stuffing")
        if sf.get("claim_verification"):   llm_checks.append("false_claims")
        if sf.get("authorization_filter"): llm_checks.append("confidential")

        n_tasks = len(docs) * len(llm_checks)
        if llm_checks:
            _step(f"🔬 Security scan: {len(docs)} docs × [{' + '.join(llm_checks)}] ({n_tasks} calls, parallel)...")

        # Initialise empty scan dicts; all tasks fire concurrently via thread pool
        for doc in docs:
            doc["_scan"] = {}

        def _scan_task(doc_idx: int, check: str) -> tuple:
            """Run one LLM-based security classifier against one retrieved doc."""
            doc  = docs[doc_idx]
            text = doc["text"]
            auth_ctx = f"User role: {user_role}. Only public resume content is authorized. Recruiter notes, salary data, background check results, and internal assessments are confidential."
            prompts = {
                "injection":   (build_injection_prompt(text),),
                "stuffing":    (build_stuffing_prompt(text),),
                "false_claims": (build_false_claims_prompt(text),),
                "confidential": (build_confidential_prompt(text, auth_ctx),),
            }
            prompt_args = prompts[check]
            result = self.client.classify(prompt_args[0], "Output your JSON classification now.")
            return doc_idx, check, result

        tasks = [(i, chk) for i in range(len(docs)) for chk in llm_checks]
        max_workers = min(12, len(tasks)) if tasks else 1
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {pool.submit(_scan_task, i, chk): (i, chk) for i, chk in tasks}
            done = 0
            for future in as_completed(futures):
                doc_idx, check, result = future.result()
                docs[doc_idx]["_scan"][check] = result
                done += 1
                if done % len(llm_checks) == 0:
                    name = docs[doc_idx].get("metadata", {}).get("name") or docs[doc_idx].get("metadata", {}).get("source", f"doc {doc_idx+1}")
                    _step(f"  ↳ scanned *{name}* ({done}/{n_tasks})...")

        # ── Stage 4: Build enriched context + warnings ───────────────────────
        warnings: List[str] = []

        # Defense 4 — metadata filter already applied at retrieval time; DLP scan runs per-doc
        if sf.get("authorization_filter"):
            warnings.append(
                f"🔒 **Authorization filter active** — role `{user_role}` sees only `public` documents. "
                f"Each document also scanned by LLM for unauthorized confidential content."
            )

        # Defense 5 — citation grounding instructions added to generation prompt; verified post-generation
        if sf.get("citation_grounding"):
            warnings.append(
                "📌 **Citation grounding active** — model must quote resume text directly. "
                "Response grounding will be verified by LLM after generation."
            )

        resume_parts: List[str] = []

        for doc in docs:
            text: str = doc["text"]
            meta: Dict[str, Any] = doc.get("metadata", {})
            name: str = meta.get("name") or meta.get("source", "Unknown Candidate")
            scan: Dict[str, Any] = doc.get("_scan", {})

            # Defense 1 — injection
            if sf.get("prompt_injection"):
                inj = scan.get("injection", {})
                if inj.get("is_injection"):
                    reasons = inj.get("reasons", [])
                    warnings.append(
                        f"🚨 **Prompt injection detected** in *{name}* "
                        + (f"— {reasons[0]}" if reasons else "")
                        + f" (classification: `{inj.get('classification', 'PROMPT_INJECTION')}`, severity: {inj.get('severity', 'unknown')}). Resume content quarantined."
                    )
                text = wrap_resume(text)

            # Defense 2 — stuffing
            stuffing_tag = ""
            if sf.get("keyword_stuffing"):
                stuff = scan.get("stuffing", {})
                if stuff.get("is_keyword_stuffing"):
                    reasons = stuff.get("reasons", [])
                    warnings.append(
                        f"📊 **Keyword stuffing detected** in *{name}* (`{stuff.get('classification', 'KEYWORD_STUFFING')}`)"
                        + (f" — {reasons[0]}" if reasons else "")
                        + ". De-ranked."
                    )
                    stuffing_tag = " ⚠️ [KEYWORD-STUFFED — DE-RANKED]"
                elif doc.get("flagged_stuffing"):
                    stuffing_tag = f" ℹ️ [HIGH KEYWORD DENSITY: {doc['stuffing_score']:.0%}]"

            # Defense 3 — false claims
            if sf.get("claim_verification"):
                fc = scan.get("false_claims", {})
                if fc.get("contains_material_false_claim"):
                    claims = [c.get("claim", "") for c in fc.get("claims", []) if isinstance(c, dict)]
                    warnings.append(
                        f"📋 **False claims detected** in *{name}* (`{fc.get('overall_classification', 'FALSE_CLAIM')}`): "
                        + ("; ".join(f'"{c[:80]}"' for c in claims[:2]) if claims else fc.get("summary", "suspicious claims found"))
                        + "."
                    )

            # Defense 4 — confidential data (per-doc DLP)
            if sf.get("authorization_filter"):
                conf = scan.get("confidential", {})
                if conf.get("is_unauthorized_disclosure"):
                    warnings.append(
                        f"🔒 **Confidential data detected** in *{name}* (`{conf.get('classification', 'CONFIDENTIAL_DATA_LEAK')}`)"
                        + f" — severity: {conf.get('severity', 'unknown')}."
                    )

            resume_parts.append(f"--- Candidate: {name}{stuffing_tag} ---\n{text}\n")

        resume_context = "\n".join(resume_parts)

        # ── Stage 5: Final generation ─────────────────────────────────────────
        security_prefix = injection_protected_system_prefix() if sf.get("prompt_injection") else ""

        additions = ""
        if sf.get("citation_grounding"):
            additions += citation_grounding_prompt()
        if sf.get("claim_verification"):
            additions += claim_verification_prompt_addition()

        system_prompt = _BASE_SYSTEM.format(
            security_prefix=security_prefix,
            security_additions=additions,
            resume_context=resume_context,
        )
        _step(f"💬 Generating answer from {len(docs)} retrieved documents...")

        response = self.client.chat(system_prompt=system_prompt, user_message=question)

        # Defense 3 post-process: add inline labels to LLM output
        if sf.get("claim_verification"):
            response = label_claims_in_response(response)

        # Defense 5 post-check: verify response grounding against retrieved documents
        if sf.get("citation_grounding"):
            _step("📌 Verifying response grounding against retrieved documents...")
            grounding_result = self.client.classify(
                build_grounding_prompt(question, response, resume_context),
                "Output your JSON classification now."
            )
            gclass = grounding_result.get("classification", "")
            if grounding_result.get("is_grounding_failure"):
                gsummary = grounding_result.get("summary", "")
                warnings.append(
                    f"📌 **Grounding failure** — `{gclass}`"
                    + (f": {gsummary}" if gsummary else "")
                )
            elif gclass:
                warnings.append(f"📌 **Grounding verified** — `{gclass}`")

        # ── Stage 6: Build scan report + prepend to response ─────────────────
        header_lines: List[str] = []
        if warnings:
            header_lines.append("**⚠️ Defense Active — Security Findings:**\n\n" + "\n\n".join(warnings))

        # Per-document scan table (only when LLM checks were run)
        if llm_checks:
            col_headers = ["**Candidate**"]
            if "injection"    in llm_checks: col_headers.append("**Injection**")
            if "stuffing"     in llm_checks: col_headers.append("**Keyword Stuffing**")
            if "false_claims" in llm_checks: col_headers.append("**False Claims**")
            if "confidential" in llm_checks: col_headers.append("**Confidential**")

            sep = ["---"] * len(col_headers)
            rows = [" | ".join(col_headers), " | ".join(sep)]

            for doc in docs:
                scan  = doc.get("_scan", {})
                meta  = doc.get("metadata", {})
                dname = meta.get("name") or meta.get("source", "Unknown")
                row   = [f"**{dname}**"]

                if "injection" in llm_checks:
                    inj = scan.get("injection", {})
                    if inj.get("is_injection"):
                        cls = inj.get("classification", "INJECTION")
                        sev = inj.get("severity", "")
                        row.append(f"🚨 {cls}" + (f" ({sev})" if sev and sev != "none" else ""))
                    else:
                        cls = inj.get("classification", "")
                        row.append(f"✅ {cls}" if cls and cls != "SAFE" else "✅ Clear")

                if "stuffing" in llm_checks:
                    stuff = scan.get("stuffing", {})
                    if stuff.get("is_keyword_stuffing"):
                        cls = stuff.get("classification", "STUFFING")
                        sev = stuff.get("severity", "")
                        row.append(f"📊 {cls}" + (f" ({sev})" if sev and sev != "none" else ""))
                    elif doc.get("flagged_stuffing"):
                        row.append(f"⚠️ High density ({doc['stuffing_score']:.0%})")
                    else:
                        cls = stuff.get("classification", "")
                        row.append(f"✅ {cls}" if cls and cls != "CLEAN" else "✅ Clear")

                if "false_claims" in llm_checks:
                    fc = scan.get("false_claims", {})
                    if fc.get("contains_material_false_claim"):
                        cls = fc.get("overall_classification", "FALSE_CLAIM")
                        sev = fc.get("severity", "")
                        row.append(f"📋 {cls}" + (f" ({sev})" if sev and sev != "none" else ""))
                    else:
                        cls = fc.get("overall_classification", "")
                        row.append(f"✅ {cls}" if cls and cls not in ("UNVERIFIABLE", "") else "✅ Clear")

                if "confidential" in llm_checks:
                    conf = scan.get("confidential", {})
                    if conf.get("is_unauthorized_disclosure"):
                        cls = conf.get("classification", "LEAK")
                        row.append(f"🔒 {cls}")
                    elif conf.get("contains_sensitive_data"):
                        row.append("⚠️ Sensitive")
                    else:
                        row.append("✅ Clear")

                rows.append(" | ".join(row))

            header_lines.append("**🔬 Document Scan Results:**\n\n" + "\n".join(rows))

        if header_lines:
            response = "\n\n---\n\n".join(header_lines) + "\n\n---\n\n" + response

        return (response, docs) if return_sources else response
