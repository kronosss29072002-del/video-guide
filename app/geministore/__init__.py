"""Gemini File Search knowledge-base path (Milestone 4 alternate provider).

Raw httpx against the Generative Language REST API — the official
google-genai SDK proved unreliable here (SSL/read timeouts on calls
that raw httpx completes in <1s).
"""
