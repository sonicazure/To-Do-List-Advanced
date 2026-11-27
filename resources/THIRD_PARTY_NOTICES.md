# Third-party components

Libraries load dynamically from the sidecar runtime. Exact versions appear in
`config/runtime-packages.json`. Copyright and license files remain in each
`runtime/Lib/site-packages/*.dist-info/` or package directory; Python's license
is `runtime/LICENSE.txt`.

- CPython: Python Software Foundation license and bundled dependency notices.
- PySide6 Essentials / Shiboken6 / Qt: applicable LGPL v3 / GPL / commercial
  terms. Full LGPL/GPL texts are in `resources/licenses/`. Compatible libraries
  can be replaced in the runtime; application source is in `app/`.
  Source: https://code.qt.io/cgit/pyside/pyside-setup.git/
- PyMuPDF / MuPDF: AGPL or commercial licensing as specified by the component.
  Preserve its notices and evaluate applicable terms before external distribution.
- RapidOCR / PaddleOCR models: included package and model notices apply.
  The additional Latin model has a source/license notice in `resources/ocr/NOTICE.md`.
- ONNX Runtime, NumPy, OpenCV, Shapely, OpenAI SDK, HTTPX, Beautiful Soup,
  Markdownify, PyYAML and dependencies: included distribution license files apply.

The native launcher builds from `tools/Launcher.cs` using the Windows .NET
compiler. This release does not use PyInstaller or bundle the original private
virtual environments or user data. Its icon is the user's original Desktop Sticky icon.
Cloud translation model weights are not bundled; credentials are supplied by the user.

Earlier UI design references, without bundled third-party widget implementations:
https://github.com/zhiyiYo/PyQt-Fluent-Widgets and
https://github.com/zhiyiYo/PyQt-Frameless-Window.
