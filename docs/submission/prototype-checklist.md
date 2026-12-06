# Prototype submission checklist (Build with Gemini, Hack2skill)

Form: https://hack2skill.com/event/buildwithgemini/dashboard/submissions/6ae9ccaffd4f449accffac88

**Deadline: 6 December 2026, 11:59 PM IST.** Read from the form on 6 December at about 4 hours before closing.

All seven fields are required. Text fields take at most 1024 characters.

## Fields

- [ ] **Challenges** (dropdown, pick one): choose "Voice-Powered Enterprise Knowledge & Decision Agent", the same as the idea submission.
- [ ] **Prototype Brief** (text, 1024 max): draft below. Review and paste.
- [ ] **Working prototype link** (text): https://voice-agent-pew6j5v4qa-el.a.run.app
  Opens without sign-in (checked 6 December, HTTP 200). Keep `ACCESS=public` until judging ends.
- [ ] **GitHub public repository link** (text): https://github.com/sunilmorriesj/Build-With-Gemini---Hallucination-Nation
  The repository is public (checked 6 December).
- [ ] **Demo video link** (text): NOT READY. No video exists in the repo. Record it, upload it (YouTube unlisted or Drive with "anyone with the link"), and test the link in a private window. Narration is drafted: text in [video/narration.json](video/narration.json), one MP3 per scene in `video/voiceover/` (83 s in total, Google Cloud Text-to-Speech). To change a line, edit the JSON and run `scripts/make_voiceover.py`. A first cut (88 s, title cards and still screenshots, no live demo footage yet) builds from [video/bolo-video](video/bolo-video/README.md) with `npm run render`; the app recordings still have to be made and dropped in.
- [ ] **Share your build journey** (text, 1024 max): draft below. Review and paste.
- [ ] **Upload your prototype deck** (PDF only, 5 MB max): drafted, [Bolo-prototype-deck.pdf](Bolo-prototype-deck.pdf), 11 slides, 0.5 MB. Review it, then upload. To change it, edit `deck-source/deck.html` and print to PDF from Chrome (page size is set in the file).
  The measurement slide uses `scripts/run_eval.py` on `evals/questions.yaml`, run 6 December: 36/39 correct (92%), 7/7 out-of-scope questions refused, no wrong answers, median lookup 2.0 s. The three misses: two refusals after failed verification (Pulse-3 weight, Hub battery in March 2027) and one E62 answer that did not say "Wi-Fi". `evals/questions-cardiora.yaml` is for the test-flow entries, not the knowledge on main, so do not use it for the live app.

## Before pressing Submit

- [ ] Open the prototype link on a phone and a laptop in a private window, allow the microphone, ask one sample question, raise one ticket.
- [ ] Check that Vertex AI quota and credits will last through judging.
- [ ] Open the video link in a private window.
- [ ] Check the deck PDF is under 5 MB.
- [ ] Merge anything still on a branch into `main`, so the repository matches the demo.
- [ ] The form shows no "save draft" button: have all seven items ready, then fill and submit in one sitting.

## Draft: Prototype Brief (990 characters)

Bolo ("speak" in Hindi) is a voice-to-voice knowledge and decision agent for field and support teams, built on the Gemini Live API. Users ask in English, Hindi, Bengali, Marathi, Tamil, Kannada, Malayalam or Odia, can interrupt mid-answer, and hear the answer in their own language even when the source document is in English. Answers come only from a human-approved, versioned knowledge base: every reply cites its source, a verifier model checks the draft before it is spoken, and the agent says "I don't know" instead of guessing. After a spoken read-back and a yes, it acts: raises a ticket, logs a device fault or books an engineer visit. Unanswered questions are logged as content gaps, and a Knowledge page turns uploaded documents into draft entries that go through pull-request review. It runs on Cloud Run with Vertex AI and Firestore, has hold-to-talk and noisy-room modes, resumes dropped sessions, and ships with an evaluation script for accuracy, refusal rate and lookup time.

## Draft: Share your build journey (about 965 characters)

We began with the problem our own field teams face: product and pricing knowledge spread across PDFs, tickets and chat threads, and people who think in Hindi or Kannada while documents are in English. We first built the contracts and a knowledge base in Open Knowledge Format, then the Gemini Live bridge with tool calling. The hard parts were trust and real-world conditions. For trust we added a draft-then-verify answer pipeline, source citations, a refusal path and spoken confirmation before any action. For real conditions we added hold-to-talk, a noisy-room profile, session resumption on weak networks and a phone layout with loudspeaker playback. We then replaced the sample content with real Cardiora Health documents, built a Knowledge intake page that opens pull requests for human approval, deployed to Cloud Run with Firestore, and measured cost levers such as a lighter verifier model, idle close and session caps. About 600 automated tests cover it.

## Suggested demo video outline

1. The problem in one sentence (10 seconds).
2. Ask a question in Hindi or Kannada, hear the answer with its source.
3. Interrupt the agent mid-answer.
4. Ask something outside the knowledge base, hear "I don't know".
5. Raise a ticket by voice with the read-back and confirmation.
6. Upload a document on the Knowledge page and show the pull request.
7. Architecture slide and the measured numbers (10 to 20 seconds).

## Suggested deck outline (PDF)

Problem, solution, live demo screenshots, architecture ([architecture.md](../architecture.md)), how answers are kept trustworthy, measured results from `scripts/run_eval.py`, cost per conversation ([unit-economics.md](../unit-economics.md), prices there are assumptions until checked), team, next steps.
