---
id: ts-cardiora-pulse-12-e62
title: 'Cardiora Pulse-12 error E62: Wi-Fi sync timeout'
version: 1.0.0
status: approved
language: en
category: troubleshooting
source_type: document
source_ref: inbox/cardiora/12-troubleshooting-pulse-12.md#Error E62
tags:
- okf
- troubleshooting
- cardiora-pulse-12
owner: Field Service Engineering
approved_by: cardiora-import
updated: '2026-12-06'
effective_from: '2026-10-10'
facts:
  fault_code: E62
  meaning: the Cardiora Pulse-12 could not reach the local access point or the Cardiora
    Hub within 30 seconds
  escalate_to_service: false
  escalate_when: Wi-Fi finds no networks at all after a factory network reset
generated_from: okf-poc/kb/troubleshooting/ts-cardiora-pulse-12-e62.md
---

About: cardiora-pulse-12

Error E62 (Wi-Fi sync timeout) on the Cardiora Pulse-12 means the Cardiora Pulse-12 could not reach the local access point or the Cardiora Hub within 30 seconds.

## Steps to fix E62 on the Cardiora Pulse-12

1. Check that Wi-Fi is on in the Cardiora Pulse-12 and the network is in range.
2. Check that the Cardiora Hub is powered on and connected over cellular or Ethernet.
3. Re-enter the Wi-Fi password, or move closer to the gateway, and retry the sync.

## When to send an engineer for E62

- No service visit is needed. Book one only if Wi-Fi finds no networks at all after a factory network reset.

Cardiora Health and its products are fictional; this is synthetic test data.

## Facts (quote these values exactly)

- fault code (fault_code): E62
- meaning (meaning): the Cardiora Pulse-12 could not reach the local access point or the Cardiora Hub within 30 seconds
- escalate to service (escalate_to_service): false
- escalate when (escalate_when): Wi-Fi finds no networks at all after a factory network reset
- valid from: 2026-10-10
