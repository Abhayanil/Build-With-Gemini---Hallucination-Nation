---
id: ts-cardiora-hub-h14
title: 'Cardiora Hub error H14: SIM card not detected'
version: 1.0.0
status: approved
language: en
category: troubleshooting
source_type: document
source_ref: inbox/cardiora/15-troubleshooting-hub-injection.md#Error H14
tags:
- okf
- troubleshooting
- cardiora-hub
owner: Field Service Engineering
approved_by: cardiora-import
updated: '2026-12-06'
effective_from: '2026-10-20'
facts:
  fault_code: H14
  meaning: the Cardiora Hub cannot read the primary or secondary cellular SIM
  escalate_to_service: true
  escalate_when: neither SIM slot detects a SIM after testing with a known-working
    SIM
generated_from: okf-poc/kb/troubleshooting/ts-cardiora-hub-h14.md
---

About: cardiora-hub

Error H14 (SIM card not detected) on the Cardiora Hub means the Cardiora Hub cannot read the primary or secondary cellular SIM.

## Steps to fix H14 on the Cardiora Hub

1. Power off the Cardiora Hub before opening the SIM tray.
2. Reseat the Nano-SIM in slot 1 or slot 2 and check its orientation.
3. Power on the Cardiora Hub and check the cellular signal bars after 60 seconds.

## When to send an engineer for H14

- Yes, a service visit is needed if neither SIM slot detects a SIM after testing with a known-working SIM.

Cardiora Health and its products are fictional; this is synthetic test data.

## Facts (quote these values exactly)

- fault code (fault_code): H14
- meaning (meaning): the Cardiora Hub cannot read the primary or secondary cellular SIM
- escalate to service (escalate_to_service): true
- escalate when (escalate_when): neither SIM slot detects a SIM after testing with a known-working SIM
- valid from: 2026-10-20
