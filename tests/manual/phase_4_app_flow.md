# Phase 4 Manual Test - Full Mobile App Flow

Goal: Validate the end-to-end mobile workflow on a physical device (iOS or Android) against the API.

## Preconditions
1. Backend API is running and reachable from the device.
2. Test account credentials, MFA code generator, and JWT secret are configured.
3. Paper trading environment has at least one open position and one open order (for kill switch validation).
4. Mobile app build is installed on a physical device and pointed at the test API base URL.

## Test Steps
1. Launch the mobile app and log in with the admin credentials.
2. Verify the dashboard loads account summary, positions, and open orders.
3. Navigate to positions and issue a close on an open position.
4. Confirm the position shows closed and the order appears with status FILLED in the app.
5. Navigate to kill switch and activate with MFA.
6. Confirm the app shows kill switch active and safe mode enabled.
7. Verify the system status screen reflects RED (kill switch active) and safe mode details.
8. Reset the kill switch with MFA.
9. Confirm trading is re-enabled and status returns to GREEN (or YELLOW if event store is down).

## Expected Results
- Login succeeds and tokens refresh automatically in the background.
- Positions, orders, and account values load without errors.
- Closing a position produces a new order and the position is closed.
- Kill switch activation cancels open orders, submits close orders, and enters safe mode.
- System status reflects kill switch activation and reset appropriately.

## Notes
- Record device OS version, app build number, and API base URL used for the run.
- Capture any errors or unexpected latency in the app UI.
