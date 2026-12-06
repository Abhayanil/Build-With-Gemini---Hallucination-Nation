# Cardiora Pulse-3 Troubleshooting Guide Update (Error E52)

- **Document ID:** TS-P3-V2
- **Issued:** 2026-12-01
- **Owner:** Field Service Engineering
- **Product:** Cardiora Pulse-3
- **Scope:** This update extends guide TS-P3-V1 (06-troubleshooting-pulse-3.md) by adding fault code E52 while keeping E21, E34, and E47 intact.

## Error E52: Pacemaker spike filter saturation
- **Meaning:** High-amplitude pacing artifacts caused front-end signal saturation during rhythm capture.
- **Steps:**
  1. Confirm whether the patient has an active implanted pacemaker before retrying capture.
  2. Enable pacemaker spike suppression mode in the Cardiora Pulse-3 settings menu.
  3. Reduce baseline muscle tremor by relaxing the patient and checking electrode contact.
- **Service visit needed:** Yes, if Error E52 triggers repeatedly on non-paced patients or clips normal QRS complexes after a firmware check.
