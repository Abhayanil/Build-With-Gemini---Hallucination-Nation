# Cardiora Pulse-3 Troubleshooting Guide

- **Document ID:** TS-P3-V1
- **Issued:** 2026-09-15
- **Owner:** Field Service Engineering
- **Product:** Cardiora Pulse-3

## Error E21: Lead-off detected
- **Meaning:** Poor skin contact or disconnected RA, LA, or LL electrode lead.
- **Steps:**
  1. Check that all three lead snaps are firmly clipped to the electrode tabs.
  2. Clean the skin site with an alcohol wipe and allow it to dry completely.
  3. Apply fresh gel electrodes and re-verify waveform trace.
- **Service visit needed:** No. Visit only if the lead-off alert persists across two fresh electrode sets and a known-good patient cable.

## Error E34: Low battery
- **Meaning:** Battery charge has dropped below 10 percent and recording is blocked.
- **Steps:**
  1. Connect Cardiora Pulse-3 to a certified 5V USB-C power adapter.
  2. Charge for at least 30 minutes before starting a new ECG capture.
  3. Inspect the USB-C port for lint or bent pins if charging does not start.
- **Service visit needed:** No. Schedule a service visit only if the battery fails to hold charge above 20 percent after a full 3-hour charge cycle.

## Error E47: Upload failed
- **Meaning:** ECG study could not transfer to Cardiora Hub or cloud ingestion.
- **Steps:**
  1. Confirm Cardiora Pulse-3 is within 10 metres of Cardiora Hub with Bluetooth enabled.
  2. Check that Cardiora Hub shows active cellular or Wi-Fi link status.
  3. Retry upload from the device queue; keep the study stored locally if offline.
- **Service visit needed:** No. Escalate for a service visit only if local queue transfer fails after a device restart and pairing reset.
