# Third-Party Notices

This project integrates the following open-source components to provide native remote computer control (single-app window streaming, Snug adaptive mobile layout, full-desktop view, and low-latency QUIC/WebRTC transport).

---

## onekb/OpenUU (v0.12.3)

- Source: https://github.com/onekb/OpenUU
- Components used: Android native library (`libopenuu_jni.so`), JNI bridge contract (`ren.onekb.openuu.OpenUUNativeBridge` / `NativeCallbackListener`), protocol model definitions, MediaCodec/AudioTrack playback pipeline designs, optional desktop host application (macOS / Windows / Linux), and the reproducible macOS headless host build (`scripts/build_headless_remote.sh` → `DailyPilotRemote.app`).
- The Android native library is built from the v0.12.3 source by `scripts/build_openuu_android.sh`, with two changes (`scripts/openuu-android.patch`: a phone does not serve browsers over WebRTC, and a lookup service that does not answer is not reported as a wrong password) and without the calls only a host makes.
- License: MIT License

```
MIT License

Copyright (c) 2026 onekb

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

---

## rustls-platform-verifier (0.2.0)

- Source: https://github.com/rustls/rustls-platform-verifier
- Component used: Android platform TLS certificate verification helper (`org.rustls:rustls-platform-verifier:0.2.0`).
- License: MIT OR Apache-2.0 (MIT notice below)

```
MIT License

Copyright (c) 2022 1Password

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

---

## ZXing core (3.5.4)

- Source: https://github.com/zxing/zxing
- Component used: the 50 source files that reading a QR code needs, unchanged, in `apps/android-companion/src/com/google/zxing/` (the phone app scans the code that connects a computer).
- License: Apache License 2.0, in [`apps/android-companion/src/com/google/zxing/LICENSE`](apps/android-companion/src/com/google/zxing/LICENSE). Copyright ZXing authors.

---

## QR Code generator library (Project Nayuki, 1.8.0)

- Source: https://github.com/nayuki/QR-Code-generator
- Component used: the Python version, unchanged, as `daily_pilot/hub/qrcodegen.py` (draws that code on the computer).
- License: MIT License

```
QR Code generator library (Python)

Copyright (c) Project Nayuki. (MIT License)
https://www.nayuki.io/page/qr-code-generator-library

Permission is hereby granted, free of charge, to any person obtaining a copy of
this software and associated documentation files (the "Software"), to deal in
the Software without restriction, including without limitation the rights to
use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of
the Software, and to permit persons to whom the Software is furnished to do so,
subject to the following conditions:
- The above copyright notice and this permission notice shall be included in
  all copies or substantial portions of the Software.
- The Software is provided "as is", without warranty of any kind, express or
  implied, including but not limited to the warranties of merchantability,
  fitness for a particular purpose and noninfringement. In no event shall the
  authors or copyright holders be liable for any claim, damages or other
  liability, whether in an action of contract, tort or otherwise, arising from,
  out of or in connection with the Software or the use or other dealings in the
  Software.
```
