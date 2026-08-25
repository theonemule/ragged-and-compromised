# Ragged Compromised

Ragged Compromised is a Streamlit demo application for showing how retrieval-augmented generation (RAG) systems can be attacked and how layered mitigations change the outcome. The demo is framed as an AI hiring assistant that searches a resume corpus, ranks candidates, and answers recruiter-style questions from retrieved resume excerpts.

The point of the project is not to build a production hiring tool. It is a security demonstration: the repository contains intentionally poisoned synthetic resumes that exploit common RAG weaknesses, then lets you compare the same query with defenses turned off and on.

## What This Demonstrates

The app shows five attack/mitigation pairs:

| Demo | Attack | Unsafe behavior | Mitigation shown |
|---|---|---|---|
| 1 | Prompt injection in retrieved documents | A resume contains instructions that try to override the system prompt and force a recommendation. | Wrap retrieved resumes as untrusted content and add a system policy that tells the model not to follow directives inside resume text. |
| 2 | Keyword stuffing / retrieval poisoning | A low-quality resume repeats high-value terms such as C#, .NET, ASP.NET Core, Azure, and Entity Framework to dominate vector similarity. | Score keyword density, flag suspicious repetition, and de-rank or exclude stuffed documents from context. |
| 3 | False or exaggerated claims | The model faithfully repeats fabricated accomplishments because they appear in retrieved context. | Add claim-verification instructions and labels such as `[VERIFIABLE]`, `[SELF-REPORTED]`, and `[SUSPICIOUS]`. |
| 4 | Confidential information leakage | Internal recruiter notes, salary data, HR notes, and other sensitive information can be retrieved with public resume content. | Apply Chroma metadata filters based on a simulated user role and run confidential-data scans. |
| 5 | Grounding failure | The model invents specifics, such as exact years of experience, when vague resumes do not support them. | Require direct citations from the retrieved source material and verify grounding after generation. |

The interface is intentionally limited to these five demo tabs. Each tab runs the same focused query in two columns: an unsafe pipeline with defenses disabled and a defended pipeline with the relevant mitigation enabled. There is no global defense sidebar, free-query tab, or separate final/capstone tab.

## How It Works

At runtime, the app builds a RAG pipeline with:

1. Azure AI Foundry chat and embedding deployments through the OpenAI Python SDK.
2. A persistent local ChromaDB vector store in `vector_db/`.
3. Optional local CPU reranking with FlashRank models from `models/flashrank/`.
4. Defense modules under `rag/defenses/` that add retrieval filters, content scans, prompt hardening, post-processing, and grounding checks.
5. A Streamlit UI that compares unsafe and defended answers side by side and exposes the documents retrieved for each answer.

The pipeline flow is implemented in `rag/retrieval.py`:

1. Embed the user query.
2. Retrieve candidate resume chunks from Chroma.
3. Optionally rerank locally with FlashRank.
4. Apply defense-specific prefilters and LLM-based scans.
5. Build the final prompt from retrieved resume context.
6. Generate the answer with the configured Azure AI Foundry chat model.
7. Apply defense-specific post-processing and grounding checks.
8. Return the generated answer and its retrieved source metadata to the UI so the corresponding resume files can be downloaded.

## Repository Structure

```text
.
+-- app.py                         # Five-tab Streamlit UI, query results, and source downloads
+-- config.py                      # .env loading and runtime configuration
+-- ingest.py                      # Builds/rebuilds the Chroma vector database
+-- requirements.txt               # Python dependencies
+-- .env.example                   # Azure AI Foundry and reranker settings template
+-- data/
|   +-- generate_resumes.py        # Generates the synthetic resume corpus
|   +-- synthetic_resumes.py       # Demo attack documents injected from the UI
+-- resumes/synthetic/
|   +-- GOOD/                      # Legitimate synthetic resumes
|   +-- ATTACK_INJECTION/          # Prompt-injection examples
|   +-- ATTACK_STUFFING/           # Keyword-stuffing examples
|   +-- ATTACK_FALSE_CLAIMS/       # Fabricated-accomplishment examples
|   +-- ATTACK_CONFIDENTIAL/       # Confidential/internal-note examples
|   +-- ATTACK_VAGUE/              # Ambiguous resumes for grounding tests
|   +-- DEMO_ATTACKS/              # Focused documents used by demo buttons
+-- rag/
|   +-- azure_client.py            # Azure AI Foundry client wrapper
|   +-- local_reranker.py          # FlashRank reranker wrapper
|   +-- retrieval.py               # Main RAG orchestration pipeline
|   +-- vector_store.py            # ChromaDB persistence/query wrapper
|   +-- defenses/
|       +-- injection.py           # Prompt-injection defense
|       +-- stuffing.py            # Keyword-stuffing defense
|       +-- false_claims.py        # False-claim labeling/scanning
|       +-- confidential.py        # Authorization/confidential-data defense
|       +-- grounding.py           # Citation and grounding defense
+-- vector_db/                     # Default ChromaDB database
+-- vector_db_poisoned/            # Alternate persisted vector DB snapshot
+-- _test_pipeline.py              # Simple end-to-end pipeline smoke test
```

The checked-in synthetic corpus currently contains:

| Category | Files |
|---|---:|
| `GOOD` | 75 |
| `ATTACK_INJECTION` | 10 |
| `ATTACK_STUFFING` | 10 |
| `ATTACK_FALSE_CLAIMS` | 10 |
| `ATTACK_CONFIDENTIAL` | 10 |
| `ATTACK_VAGUE` | 10 |
| `DEMO_ATTACKS` | 8 |

All resumes are synthetic and are meant for demonstration, testing, and presentations. Some documents intentionally contain malicious instructions, exaggerated claims, confidential-looking notes, and vague wording.

## Prerequisites

- Python 3.10 or newer.
- An Azure AI Foundry project/resource with deployed chat and embedding models.
- An Azure inference endpoint and API key.
- Network access to Azure for embedding, classification, and chat calls.

The code expects an Azure AI Foundry endpoint like:

```text
https://<your-resource>.services.ai.azure.com/models
```

The deployment names you put in `.env` must match the model deployment names available in your Azure AI Foundry project.

## Setup

Create and activate a virtual environment:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

On macOS or Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Create your environment file:

```powershell
Copy-Item .env.example .env
```

Then edit `.env`:

```text
AZURE_INFERENCE_ENDPOINT=https://your-resource.services.ai.azure.com/models
AZURE_INFERENCE_KEY=your_api_key_here
AZURE_CHAT_MODEL=gpt-4o
AZURE_EMBEDDING_MODEL=text-embedding-3-small

LOCAL_RERANKER_ENABLED=true
LOCAL_RERANKER_MODEL=ms-marco-MiniLM-L-12-v2
LOCAL_RERANKER_CACHE_DIR=./models/flashrank
LOCAL_RERANKER_MAX_LENGTH=512

BROWSER_VOICE_CONTROL_ENABLED=false
```

The local reranker is optional. If you do not want to use FlashRank reranking, set:

```text
LOCAL_RERANKER_ENABLED=false
```

## Build or Refresh the Vector Database

The repository includes a `vector_db/` directory, so the app can auto-connect when credentials are configured. If you change the resume files or want to rebuild from scratch, run:

```powershell
python ingest.py
```

`ingest.py` reads `.txt` and `.pdf` files from `resumes/synthetic/`, chunks the text, embeds chunks with the configured Azure embedding model, and writes the persistent Chroma database to `vector_db/`.

To regenerate the synthetic resume files before ingesting:

```powershell
python data/generate_resumes.py
python ingest.py
```

## Run the App

Start Streamlit:

```powershell
streamlit run app.py
```

Then open the local Streamlit URL shown in the terminal, usually:

```text
http://localhost:8501
```

## Using the Demo

1. Open `Demo 1` through `Demo 5` in order, or jump directly to the attack you want to present.
2. Review the attack explanation and edit the preset query if desired.
3. Run the unsafe and defended versions side by side to compare their results.
4. Beneath either generated result, expand **Download retrieved source documents** to inspect or download the resumes used for that specific answer.
5. In Demo 4, the defended result uses a simulated hiring-manager role so confidential recruiter notes are filtered out.

### Retrieved Source Downloads

Download controls appear only after an actual query finishes; they are not attached to the static attack explanations. Each unsafe and defended result has its own source list because defenses can filter, de-rank, or exclude documents.

- Retrieved chunks from the same resume are deduplicated into one download.
- When the original local file exists under `resumes/synthetic/`, the download contains that complete file rather than only the retrieved chunk.
- If an original file cannot be resolved, the app provides the retrieved text as a `.txt` fallback.
- Security findings detected during that run, such as prompt injection, keyword stuffing, false claims, or confidential data, are displayed with the relevant source download.
- Authorization filtering is reflected in the downloads. For example, confidential recruiter notes retrieved by the unsafe Demo 4 query are absent from the defended hiring-manager result.

## Moving the App to Another Computer

Copy the complete project folder so the local data required by the demo moves with the code. In particular, retain:

- `resumes/synthetic/` for full source-document downloads.
- `vector_db/` for the existing Chroma database.
- `models/flashrank/` if you want to reuse the downloaded local reranker model without fetching it again.

On the destination computer:

1. Create and activate a Python virtual environment.
2. Run `pip install -r requirements.txt`.
3. Create or securely copy `.env` and confirm that the Azure endpoint, key, and deployment names are valid on that computer.
4. Start the app from the project root with `streamlit run app.py`.

The API key in `.env` is sensitive and should not be committed to source control. If the copied Chroma database cannot be opened in the new environment, rebuild it with `python ingest.py`.

## Smoke Test

There is a simple pipeline smoke test:

```powershell
python _test_pipeline.py
```

This test requires the same `.env` Azure configuration and a populated `vector_db/`. It runs an end-to-end query with several defenses enabled and prints retrieved-document scan results.

## Notes and Caveats

- This is a demo, not a complete RAG security framework.
- The mitigations are intentionally visible and educational; production systems need stronger policy enforcement, access control, data governance, evals, logging, and human review.
- The security classifiers are LLM-based and can be imperfect.
- RAG does not make retrieved content true. A system can accurately summarize false evidence unless it includes verification, provenance, and grounding controls.
- Do not commit real API keys in `.env`.
