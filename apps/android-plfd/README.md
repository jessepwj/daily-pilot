# plfd：按需起的快截图 + 点击助手

给 `scripts/fastdev.py` 用，手机上不常驻。构建：`./build.sh`（产物 `out/plfd.jar`，12KB）。用法、安全设计和开关见 `scripts/fastdev.py` 开头。

- `Screenshot.java`：改自 Handsets（MIT，github.com/elliotgao2/handsets，2026-06 版）的 Screenshot.java，去掉 UiAutomation、安全窗口探测、视频流；帧改成只数「画面真变了」的（稀疏像素哈希，不逐帧拷贝）。
- `Input.java`：InputManager.injectInputEvent，手势形状参照 Handsets 的 Input.java。
- `Server.java` / `Main.java`：自写。第一帧口令、七个命令白名单、只听 127.0.0.1、空闲自退。
