# Credits and scope

The [MIT license](LICENSE) covers the original project. Third-party software, model weights and services retain their own terms. The repository includes source, synthetic examples and the demonstration film. It does not distribute installed packages, container images or model weights.

| Component | Role |
| --- | --- |
| [OpenClaw 2026.12.13](https://github.com/openclaw/openclaw/tree/v2026.12.13) | Tool calls and structured explanation choices, running on [Node.js](https://nodejs.org/) |
| [NVIDIA OpenShell 0.1.12](https://github.com/ai-openshell/openshell/tree/v0.1.12) | The sandbox, effective policy and process isolation on Linux with [Docker](https://www.docker.com/) |
| [Qwen team](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507) | Qwen3 4B Instruct, [Ollama distribution](https://ollama.com/library/qwen3:4b-instruct), Q4_K_M |
| [Ollama 0.40.23](https://github.com/ollama/ollama) | Local inference with cloud access disabled during the measured runs |
| [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk), [AnyIO](https://github.com/agronholm/anyio), [Pydantic](https://github.com/pydantic/pydantic) | Read-only tools, process boundaries and validation |
| [uv](https://github.com/astral-sh/uv), [pytest](https://github.com/pytest-dev/pytest) | Packaging and verification. See [project metadata](pyproject.toml) and the [dependency lockfile](uv.lock). |
| [Playwright](https://playwright.dev/python/) and [FFmpeg](https://ffmpeg.org/) | Local application screen capture, editing, encoding and English captions |
| [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) and [Kokoro ONNX](https://github.com/thewh1teagle/kokoro-onnx) | Offline synthetic English narration using the af_heart voice. The application does not depend on these tools. |
| [OpenAI Codex](https://openai.com/codex/) | Assistance with implementation, tests, debugging, writing and presentation materials |

An earlier recovery and replay prototype informed the choice of problem. This investigation uses synthetic records and offers no financial actions. [Reap’s webhook reference](https://reap-paas.readme.io/reference/webhook-events) informed the status vocabulary. No provider endorsement is implied.

The example workflow uses a local model and requires no hosted inference subscription, payment account or real payment credentials. Reproduction requires local hardware, storage and initial downloads. The [setup guide](docs/setup/README.md) distinguishes the offline tests from the Linux sandbox demonstration.
