# PuntoCero para iPhone (iOS)

PuntoCero cuenta con dos modalidades oficiales para iPhone:

## 1. Instalación inmediata hoy mismo (sin Mac ni App Store)
Cualquier iPhone (iOS 15+) puede instalar PuntoCero a pantalla completa y sin barra de Safari en 10 segundos:

1. Abre **`https://puntocero-production.up.railway.app`** en **Safari** en tu iPhone.
2. Toca el botón **Compartir** (`↑` en la barra inferior).
3. Elige **«Agregar a inicio»** → **Agregar**.
4. Abre el ícono verde/lima **PuntoCero**: arranca con splash `#122b24`, ícono nativo de 180×180, respeto a **Notch / Dynamic Island** y barra inferior, dictado por voz (`es-MX`), WhatsApp y efectivo sin señal.

## 2. App nativa SwiftUI para TestFlight y App Store
Este directorio contiene el proyecto nativo iOS (`mx.puntocero.app`, iOS 16+, SwiftUI + `WKWebView` + Universal Links + permisos de micrófono y WhatsApp).

### Compilar en Mac con Xcode
```bash
brew install xcodegen
cd ios
xcodegen generate
open PuntoCero.xcodeproj
```
Selecciona tu **Team** de Apple Developer en *Signing & Capabilities*, configura la variable `APPLE_TEAM_ID` en Railway (para `/.well-known/apple-app-site-association`) y usa **Product → Archive** para subir a TestFlight / App Store Connect.

### Compilar desde Windows vía GitHub Actions (`macos-15`)
El workflow [`.github/workflows/ios-build.yml`](../.github/workflows/ios-build.yml) compila y valida el proyecto Swift en la nube de macOS automáticamente (gratis para simulador), y genera un `.ipa` firmado cuando se configuran en GitHub Secrets:
- `APPLE_TEAM_ID`
- `IOS_P12_BASE64` y `IOS_P12_PASSWORD`
- `IOS_PROVISION_PROFILE_BASE64`
