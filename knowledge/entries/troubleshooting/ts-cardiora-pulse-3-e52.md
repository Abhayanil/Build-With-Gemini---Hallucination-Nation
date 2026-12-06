---
id: ts-cardiora-pulse-3-e52
title: 'Cardiora Pulse-3 error E52: Pacemaker spike filter saturation'
version: 1.0.0
status: approved
language: en
category: troubleshooting
source_type: document
source_ref: inbox/cardiora/13-troubleshooting-pulse-3-update.md#Error E52
tags:
- okf
- troubleshooting
- cardiora-pulse-3
owner: Field Service Engineering
approved_by: cardiora-import
updated: '2026-12-06'
effective_from: '2026-12-01'
facts:
  fault_code: E52
  meaning: high-amplitude pacing artifacts saturated the signal front end during rhythm
    capture
  escalate_to_service: true
  escalate_when: E52 triggers repeatedly on patients without a pacemaker, or clips
    normal QRS complexes after a firmware check
generated_from: okf-poc/kb/troubleshooting/ts-cardiora-pulse-3-e52.md
---

About: cardiora-pulse-3

Error E52 (Pacemaker spike filter saturation) on the Cardiora Pulse-3 means high-amplitude pacing artifacts saturated the signal front end during rhythm capture.

## Steps to fix E52 on the Cardiora Pulse-3

1. Confirm whether the patient has an active implanted pacemaker before retrying.
2. Turn on pacemaker spike suppression mode in the Cardiora Pulse-3 settings menu.
3. Reduce muscle tremor: relax the patient and check electrode contact.

## When to send an engineer for E52

- Yes, a service visit is needed if E52 triggers repeatedly on patients without a pacemaker, or clips normal QRS complexes after a firmware check.

Cardiora Health and its products are fictional; this is synthetic test data.

## Facts (quote these values exactly)

- fault code (fault_code): E52
- meaning (meaning): high-amplitude pacing artifacts saturated the signal front end during rhythm capture
- escalate to service (escalate_to_service): true
- escalate when (escalate_when): E52 triggers repeatedly on patients without a pacemaker, or clips normal QRS complexes after a firmware check
- valid from: 2026-12-01
