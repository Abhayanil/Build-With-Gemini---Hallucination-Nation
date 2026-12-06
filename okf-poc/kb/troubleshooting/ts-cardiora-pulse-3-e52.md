---
id: ts-cardiora-pulse-3-e52
type: troubleshooting
title: 'Cardiora Pulse-3 error E52: Pacemaker spike filter saturation'
entity: cardiora-pulse-3
status: approved
version: 1
effective_from: '2026-12-01'
owner: Field Service Engineering
source:
  doc: inbox/cardiora/13-troubleshooting-pulse-3-update.md
  section: Error E52
approved_by: cardiora-import
approved_on: '2026-12-06'
languages:
- en
relations: []
facts:
- key: fault_code
  value: E52
  provenance: extracted
- key: meaning
  value: high-amplitude pacing artifacts saturated the signal front end during rhythm
    capture
  provenance: extracted
- key: escalate_to_service
  value: true
  provenance: extracted
- key: escalate_when
  value: E52 triggers repeatedly on patients without a pacemaker, or clips normal
    QRS complexes after a firmware check
  provenance: extracted
---

Error E52 (Pacemaker spike filter saturation) on the Cardiora Pulse-3 means high-amplitude pacing artifacts saturated the signal front end during rhythm capture.

## Steps to fix E52 on the Cardiora Pulse-3

1. Confirm whether the patient has an active implanted pacemaker before retrying.
2. Turn on pacemaker spike suppression mode in the Cardiora Pulse-3 settings menu.
3. Reduce muscle tremor: relax the patient and check electrode contact.

## When to send an engineer for E52

- Yes, a service visit is needed if E52 triggers repeatedly on patients without a pacemaker, or clips normal QRS complexes after a firmware check.

Cardiora Health and its products are fictional; this is synthetic test data.
