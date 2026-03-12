# Algo Trading Mobile (React Native)

## Quick Start

```bash
cd mobile
npm install
npm run android
```

## Required Configuration

- **API server URL**: Set in the Settings screen (defaults to `http://10.0.2.2:8000` for Android emulator).
- **Alpaca fallback**: Store a dedicated Alpaca key pair (read + close positions) in Settings.

## Push Notifications (FCM)

This app registers for FCM device tokens on Android using `expo-notifications`. To receive notifications in a production build, add your Firebase config:

1. Create a Firebase project and Android app id matching `com.algotrading.mobile`.
2. Download `google-services.json` and place it at `mobile/google-services.json`.
3. Configure your build to include the file when creating a standalone build.

The device token is stored in secure storage under `notifications.fcm_token` and can be synced to the API server as needed.
