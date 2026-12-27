"""Puts fresh documents and questions before the retriever of the runtime. It runs in a process of the runtime.

    PYTHONPATH=native/python PYTHON native/python/eval/tests/portfolio/retrieval_worker.py < served.json > answers.json

It gets no family, condition or expected passage. It imports the runtime, and the evaluator never imports it.
"""

import asyncio
import json
import sys

from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.retrieval.bench.corpus import document_of, memory_store
from dsi_intelligence.retrieval.retriever import create_retriever


async def main():
    given = json.load(sys.stdin)
    documents = {"store": memory_store([document_of(d) for d in given["documents"]]), "purpose": "engineering", "audience": "programme"}
    retriever = create_retriever(documents=documents, exclusion=exclusion_list(version="portfolio"))
    out = {}
    for q in given["questions"]:
        r = await retriever.search(query=q["query"], as_of=q["as_of"], k=5)
        out[q["id"]] = {"status": r["status"], "passages": [{"id": p["id"], "supported": p["supported"]} for p in r["passages"]]}
        if "parts" in r:
            out[q["id"]]["parts"] = [{"status": p["status"], "passages": p["passages"]} for p in r["parts"]]
    json.dump(out, sys.stdout)


asyncio.run(main())
