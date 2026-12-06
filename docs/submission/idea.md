# Idea submission (Build with Gemini, Hack2skill)

**Product:** Bolo

**Challenge:** Voice-Powered Enterprise Knowledge & Decision Agent

## What is the idea about?

Bolo ("speak" in Hindi) is a voice-to-voice Knowledge & Decision Agent built on the Gemini Live API for field and support teams who work away from a desk. Agents speak in Hindi, Kannada, Tamil or a mix with English, interrupt mid-answer, and get a spoken answer in their own language, even when the source document is in English. Answers come only from one human-approved, versioned knowledge base (Open Knowledge Format + RAG). Every reply carries its source and version, a verifier checks it before it is spoken, and the agent says "I don't know" instead of guessing. After a spoken read-back and confirmation, the agent acts: it raises a ticket or logs a device fault (mock ticketing system in the POC). Unanswered questions are logged as content gaps, and spoken tips can be captured as new knowledge entries, so the knowledge base stays current.

## What problem are we solving?

Product, pricing and scheme knowledge sits across PDFs, tickets, wikis and chat threads. The copies drift apart, so finding the latest, accurate answer is slow and people give inconsistent answers. Field and support teams work on the move, cannot stop to type, and think in Hindi, Kannada or Tamil while most documents are in English. They end up calling seniors or asking in WhatsApp groups, and acting on an answer (raising a ticket, logging a device fault) means switching to another system.

## Technology stack

Gemini Live API on Google Cloud for real-time audio-to-audio dialogue, interruptions and tool calling. Gemini models for structuring documents, synthesising answers from retrieved text and verifying them. Open Knowledge Format entries validated and versioned in Git, with pull-request review as the human approval gate. Vector database with metadata filters for retrieval (RAG) over approved entries only. Web client streaming the microphone, and a mock ticketing REST API for tickets and fault logs. Hosted on Google Cloud for the proof of concept.

## Impact

Faster, trusted answers for field and support teams: one source of truth removes version drift, and voice in their own language removes typing and English barriers. We expect fewer interruptions to seniors and fewer inconsistent answers reaching customers, and a confirmed voice action closes the loop without switching systems. During the POC we will measure response latency, answer accuracy, task completion rate, time saved per lookup, language coverage and cost per resolved query.
