---
id: ts-cardiora-pulse-3-e21
type: troubleshooting
title: 'Cardiora Pulse-3 error E21: Lead-off detected'
entity: cardiora-pulse-3
status: approved
version: 1
effective_from: '2026-09-15'
owner: Field Service Engineering
source:
  doc: inbox/cardiora/06-troubleshooting-pulse-3.md
  section: Error E21
approved_by: cardiora-import
approved_on: '2026-12-06'
languages:
- en
relations: []
facts:
- key: fault_code
  value: E21
  provenance: extracted
- key: meaning
  value: poor skin contact or a disconnected RA, LA or LL electrode lead
  provenance: extracted
- key: escalate_to_service
  value: false
  provenance: extracted
- key: escalate_when
  value: the lead-off alert persists across two fresh electrode sets and a known-good
    patient cable
  provenance: extracted
---

Error E21 (Lead-off detected) on the Cardiora Pulse-3 means poor skin contact or a disconnected RA, LA or LL electrode lead.

## Steps to fix E21 on the Cardiora Pulse-3

1. Check that all three lead snaps are firmly clipped to the electrode tabs.
2. Clean the skin with an alcohol wipe and let it dry completely.
3. Apply fresh gel electrodes and check the waveform trace again.

## When to send an engineer for E21

- No service visit is needed. Book one only if the lead-off alert persists across two fresh electrode sets and a known-good patient cable.

Cardiora Health and its products are fictional; this is synthetic test data.
