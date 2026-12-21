"""Talking to language models: one transport, one provider interface.

`openai_compat` is the HTTP client for OpenAI-compatible servers on this machine
(llama.cpp's llama-server, LM Studio, Ollama's /v1). `provider` is the interface the
Librarian's agents call, so the agent code never depends on which model answered.
Translation uses the same transport.
"""
