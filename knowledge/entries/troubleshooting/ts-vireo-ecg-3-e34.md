---
id: ts-vireo-ecg-3-e34
title: Vireo ECG-3 error E34
version: 1.0.0
status: approved
language: en
category: troubleshooting
source_type: document
source_ref: inbox/dev/d08-troubleshooting-ecg-3.md#Error E34
tags:
- okf
- troubleshooting
- vireo-ecg-3
owner: Customer Support Operations
approved_by: gold-fixture
updated: '2026-09-25'
effective_from: '2026-09-25'
facts:
  fault_code: E34
  meaning: battery critically low, recording will stop
  escalate_to_service: false
  battery_threshold_percent: 5
fact_units:
  battery_threshold_percent: percent
generated_from: okf-poc/kb/troubleshooting/ts-vireo-ecg-3-e34.md
---

About: vireo-ecg-3

Error E34 on the Vireo ECG-3 means: the battery has dropped below 5 percent and recording will stop.

## Steps to fix E34 on the Vireo ECG-3

1. Connect the USB-C charger.
2. Wait 10 minutes before resuming a recording.

## When to escalate E34

- No service visit is needed.

Vireo Cardiac Systems and its products are fictional; this is synthetic data from okf-poc.

## Facts (quote these values exactly)

- fault code (fault_code): E34
- meaning (meaning): battery critically low, recording will stop
- escalate to service (escalate_to_service): false
- battery threshold percent (battery_threshold_percent): 5 percent
- valid from: 2026-09-25
