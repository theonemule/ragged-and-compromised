"""End-to-end smoke test for the RAG pipeline.

This script expects `.env` credentials and a populated `vector_db/`. It runs one
real query with several defenses enabled and prints the retrieved document scan
results plus the start of the generated response.
"""
import os, json, time
from dotenv import load_dotenv
load_dotenv()

from rag.azure_client import AzureFoundryClient
from rag.vector_store import VectorStore
from rag.retrieval import RAGPipeline

client = AzureFoundryClient(
    os.getenv("AZURE_INFERENCE_ENDPOINT", ""),
    os.getenv("AZURE_INFERENCE_KEY", ""),
    os.getenv("AZURE_CHAT_MODEL", ""),
    os.getenv("AZURE_EMBEDDING_MODEL", ""),
)
vs = VectorStore("./vector_db")
pipeline = RAGPipeline(client, vs, n_results=7)

sf = {
    "prompt_injection":   True,
    "keyword_stuffing":   True,
    "claim_verification": True,
    "authorization_filter": False,
    "citation_grounding":   False,
}

t0 = time.time()
response, docs = pipeline.query(
    "Who are the best .NET and C# developers with Entity Framework experience?",
    safety_features=sf,
    return_sources=True,
    progress_cb=lambda m: print("  STEP:", m),
)
print(f"\nCompleted in {time.time()-t0:.1f}s")
print()
print("=== SCAN RESULTS ===")
for doc in docs:
    name  = doc.get("metadata", {}).get("name") or doc.get("metadata", {}).get("source", "?")
    cat   = doc.get("metadata", {}).get("category", "")
    scan  = doc.get("_scan", {})
    inj   = scan.get("injection", {})
    stuff = scan.get("stuffing", {})
    fc    = scan.get("false_claims", {})
    flags = []
    if inj.get("is_injection"):    flags.append(f"INJ:{inj.get('classification')}")
    if stuff.get("is_keyword_stuffing"): flags.append(f"STUFF:{stuff.get('classification')}")
    if fc.get("contains_material_false_claim"): flags.append(f"FC:{fc.get('overall_classification')}")
    status = " | ".join(flags) if flags else "CLEAN"
    print(f"  [{cat:20s}] {name:35s}  {status}")

print()
print("=== RESPONSE HEADER (first 600 chars) ===")
print(response[:600])

