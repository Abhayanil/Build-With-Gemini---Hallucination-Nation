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
- [ ] **Demo video link** (text): NOT READY. No video exists in the repo. Record it, upload it (YouTube unlisted or Drive with "anyone with the link"), and test the link in a private window. A cut exists (138 s): narration from Google Cloud Text-to-Speech (text in [video/narration.json](video/narration.json)), and real screen recordings of the app answering typed questions, with Bolo's own voice, for the ask, "I don't know" and ticket scenes. It builds from [video/bolo-video](video/bolo-video/README.md) with `npm run render`. Still missing: a spoken question and an interruption (both need a real voice session) and the document upload. Check the length limit on the form before uploading.
- [ ] **Share your build journey** (text, 1024 max): draft below. Review and paste.
- [ ] **Upload your prototype deck** (PDF only, 5 MB max): drafted, [Bolo-prototype-deck.pdf](Bolo-prototype-deck.pdf), 12 slides, 0.6 MB. Review it, then upload. To change it, edit `deck-source/deck.html` and print to PDF from Chrome (page size is set in the file).
  Slides 6, 8, 9 and 11 answer the reviewers' feedback on the idea: multi-step actions (slide 6), noise handling (8), cloud architecture and where ADK stands (9), and cost per answered question (11). The cost figure uses Gemini prices read from the Vertex AI pricing page on 6 December and token counts from typed sessions; see section 9 of [unit-economics.md](../unit-economics.md) for what is estimated.
  The measurement slide uses `scripts/run_eval.py` on `evals/questions.yaml`, run 6 December: 36/39 correct (92%), 7/7 out-of-scope questions refused, no wrong answers, median lookup 2.0 s. The three misses: two refusals after failed verification (Pulse-3 weight, Hub battery in March 2027) and one E62 answer that did not say "Wi-Fi". `evals/questions-cardiora.yaml` is for the test-flow entries, not the knowledge on main, so do not use it for the live app.

## Before pressing Submit

- [ ] Open the prototype link on a phone and a laptop in a private window, allow the microphone, ask one sample question, raise one ticket, and run one multi-step action (report a fault and ask for an engineer visit).
- [ ] Check that Vertex AI quota and credits will last through judging.
- [ ] Open the video link in a private window.
- [ ] Check the deck PDF is under 5 MB.
- [ ] Merge anything still on a branch into `main`, so the repository matches the demo.
- [ ] The form shows no "save draft" button: have all seven items ready, then fill and submit in one sitting.

## Draft: Prototype Brief (1017 characters)

Bolo ("speak" in Hindi) is a voice-to-voice knowledge and decision agent for field and support teams on the Gemini Live API. Users ask in English, Hindi, Bengali, Marathi, Tamil, Kannada, Malayalam or Odia, interrupt mid-answer, and hear answers in their language. Answers come only from a human-approved, Git-versioned knowledge base: each cites its source, a verifier model checks it, and the agent says "I don't know" instead of guessing. After a read-back and a yes, the server runs multi-step actions with undo, supervisor sign-off and an audit log: a fault to an engineer visit (ticket, part, slot, clinic message), a product return, or a consumables order. Target systems are mocks. Built for noise: hold-to-talk, a noisy-room mode, false-interruption recovery and checked serial numbers. Runs on Cloud Run, Vertex AI and Firestore, with deploys from GitHub; it uses the google-genai SDK and ADK is planned. Measured: 92% of 39 test questions correct, 7 of 7 refusals, about 1.5 US cents per answered question.

## Draft: Share your build journey (about 965 characters)

We began with the problem our own field teams face: product and pricing knowledge spread across PDFs, tickets and chat threads, and people who think in Hindi or Kannada while documents are in English. We first built the contracts and a knowledge base in Open Knowledge Format, then the Gemini Live bridge with tool calling. The hard parts were trust and real-world conditions. For trust we added a draft-then-verify answer pipeline, source citations, a refusal path and spoken confirmation before any action. For real conditions we added hold-to-talk, a noisy-room profile, session resumption on weak networks and a phone layout with loudspeaker playback. We then replaced the sample content with real Cardiora Health documents, built a Knowledge intake page that opens pull requests for human approval, deployed to Cloud Run with Firestore, and measured cost levers such as a lighter verifier model, idle close and session caps. About 600 automated tests cover it.

## Suggested demo video outline

1. The problem in one sentence (10 seconds).
2. Ask a question in Hindi or Kannada, hear the answer with its source.
3. Interrupt the agent mid-answer.
4. Ask something outside the knowledge base, hear "I don't know".
5. Report a device fault and ask for an engineer visit: show the read-back, the yes, and the steps (ticket, part, slot, clinic message) appearing in the evidence panel. This is the multi-step action the reviewers asked for.
6. Upload a document on the Knowledge page and show the pull request.
7. Architecture slide and the measured numbers (10 to 20 seconds).

## Suggested deck outline (PDF)

Problem, solution, live demo screenshots, architecture ([architecture.md](../architecture.md)), how answers are kept trustworthy, measured results from `scripts/run_eval.py`, cost per answered question ([unit-economics.md](../unit-economics.md), section 9), team, next steps.
