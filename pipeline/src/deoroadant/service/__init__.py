"""Model service for the web app: perception re-scoring and the planner's question workflows.

Most questions are answered by fixed workflows (closures, what-if edits, explanations, rankings, traffic
numbers). Only questions no workflow recognises go to the language model, with numbers prepared here.

Run: uv run uvicorn deoroadant.service.app:app --port 8788
"""
