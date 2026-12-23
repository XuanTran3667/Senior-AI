<p align="center">
  <img src="docs/assets/senior-ai-banner.svg" width="100%" alt="Senior AI — Universal AI Skills Ecosystem">
</p>

<div align="center">

# Senior AI

**Hệ sinh thái quản lý AI Skills đa nền tảng, có kiểm chứng và an toàn.**

`Python ≥ 3.12` · `CLI: uase` · `SQLite` · `MIT` · `0.1.0 pre-release`

[Khởi động nhanh](#khởi-động-nhanh) · [Tính năng](#senior-ai-làm-được-gì) · [Kiến trúc](#kiến-trúc) · [Tài liệu](#tài-liệu) · [English](README.md)

</div>

> **Trạng thái:** mã nguồn phát triển 0.1.0, chưa phải bản phát hành ổn định. Công cụ quản lý Skill, không phải một mô hình AI hoặc ứng dụng trò chuyện độc lập. Kiểm thử offline và môi trường giả lập khác với xác nhận API trực tiếp hay giao diện Antigravity App. Xem [giới hạn](docs/limitations.md).

## Vì sao Senior AI ra đời?

AI Skills hiện nằm rải rác ở nhiều kho và dùng các định dạng khác nhau. Người dùng muốn tìm, đánh giá, tổ chức và cài đặt Skill mà không phải chép thủ công hoặc chấp nhận mọi script và hướng dẫn của bên thứ ba.

Senior AI cung cấp một quy trình thống nhất, ưu tiên dữ liệu cục bộ, phân biệt đánh giá tĩnh với kiểm chứng chức năng, và luôn kiểm tra trước khi thực hiện thay đổi. Tên kỹ thuật **UASE** (Universal AI Skills Ecosystem) giữ nguyên để tương thích các tài liệu, mã và lệnh cũ.

## Senior AI làm được gì?

| Lớp chức năng | Mô tả |
|---|---|
| **Discover** | Tìm ứng viên qua 8 bộ nguồn: local FS, GitHub, GitLab, Hugging Face, skills.sh, MCP Registry, awesome web, well-known. Giữ rõ loại tài nguyên, giấy phép và tương thích chưa biết. |
| **Analyze** | Đọc cấu trúc `SKILL.md`, metadata, liên kết nội bộ, nội dung và giấy phép. Tách dữ kiện xác minh được khỏi đánh giá heuristic. |
| **Create & Edit** | Tạo Skill từ prompt, repository, tài liệu hoặc workflow; chỉnh sửa, so sánh, chia/gộp và rollback từ snapshot. |
| **Evaluate** | Bốn tầng L1–L4: cấu trúc, chất lượng/an ninh, runner có kiểm soát, benchmark/hồi quy; xem báo cáo HTML offline. |
| **Compatibility & Install** | Ma trận 11 platform spec, gồm các bề mặt Antigravity, Claude, Cursor, Windsurf, Copilot, Gemini CLI, generic. Dry-run, manifest SHA-256, xác nhận trước khi ghi và chỉ gỡ file do UASE quản lý. |
| **Registry & Updates** | Registry SQLite FTS5, lưu các phiên bản, kiểm tra cập nhật không ghi đè, xuất/nhập bundle và backup/restore với nhật ký phục hồi. |

> **An toàn:** static scan chỉ là kiểm tra văn bản, không chứng minh script an toàn khi chạy; SubprocessRunner không phải sandbox hệ điều hành. Không bật thực thi hoặc cài global mặc định.

## Kiến trúc

```mermaid
flowchart LR
    U["CLI / Python API / Meta-Skill"] --> D["Discover & Analyze"]
    D --> C["Create & Edit"]
    C --> T["Evaluate L1–L4"]
    T --> P["Compatibility & Preview"]
    P --> I["Explicit Install"]
    I --> R["Registry & Update"]
    S["Core / Security / Path Guards"] -.-> D
    S -.-> T
    S -.-> I
    R --> B["SQLite / versioned skills / backups"]
```

| Thư mục | Trách nhiệm |
|---|---|
| `src/uase/core/` | Cấu hình, model Pydantic, frontmatter, hashing, khóa và lưu trữ. |
| `src/uase/security/` | Scanner tĩnh, chống path traversal/zip-slip, xác định phạm vi giấy phép. |
| `src/uase/adapters/` | Nguồn khám phá, generator, runner, chuyển đổi nền tảng. |
| `src/uase/modules/` | Các dịch vụ vòng đời Skill và Registry. |
| `src/uase/cli.py` | Giao diện dòng lệnh Typer. |
| `.agents/skills/uase-manager/` | Meta-Skill điều phối trong workspace. |
| `tests/`, `.github/workflows/` | Unit/integration test và cấu hình CI. |
| `docs/` | Hướng dẫn, kiến trúc, bảo mật, giới hạn, khôi phục. |

Chi tiết: [Architecture](docs/architecture.md) · [Security model](docs/security-model.md) · [Compatibility](docs/compatibility.md).

## Khởi động nhanh

**Yêu cầu:** Python 3.12 trở lên, Git; cài đặt phụ thuộc cần kết nối mạng hoặc kho wheel sẵn có.

### Windows PowerShell

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\uase.exe version
.\.venv\Scripts\uase.exe --help
```

### Linux / macOS

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/uase version
.venv/bin/uase --help
```

Ví dụ sau sử dụng tên lệnh `uase` khi môi trường ảo đã được kích hoạt. Ưu tiên dữ liệu cô lập bằng `--data-dir` hoặc `UASE_DATA_DIR`.

```bash
uase analyze .agents/skills/uase-manager --json
uase test run .agents/skills/uase-manager --runner static --json
uase compatibility matrix .agents/skills/uase-manager
```

Các lệnh trên đọc và đánh giá Skill sẵn có, không cài đặt hoặc chạy script không tin cậy. Xem [hướng dẫn cài đặt](docs/installation.md), [User guide](docs/user-guide.md) và [CLI reference](docs/cli-reference.md) để tạo, cài thử, đăng ký và sao lưu.

## Kiểm thử và phát triển

```bash
python -B -m compileall -q src/uase
python -B -m pytest -p no:cacheprovider -q
```

Workflow gốc kiểm Python 3.12/3.13 trên Windows và Ubuntu. Các adapter mạng sử dụng mock/fixture trong test; API ngoài, UI Antigravity và một số hành vi platform cần thử thực tế. Không coi cấu hình CI là kết quả CI đã chạy.

| Giai đoạn kế thừa | Phạm vi |
|---|---|
| Foundation / D1 | Core, hardening, tạo và chỉnh sửa Skill |
| D2 | Đánh giá bốn tầng, HTML viewer và bộ nguồn |
| D3 | Tương thích nền tảng, cài an toàn, giám sát cập nhật |
| D4 / E / E+ | Tích hợp discovery, Meta-Skill, ổn định và workflows |
| F | Tài liệu production-readiness và cấu hình CI; không đồng nghĩa bản ổn định |

Lịch sử gốc: [CHANGELOG](CHANGELOG.md). Phạm vi xác minh mới khi khôi phục: [Recovery & verification](docs/recovery/README.md).

## Tài liệu

| Bắt đầu | Tham chiếu kỹ thuật |
|---|---|
| [Installation](docs/installation.md) | [Architecture](docs/architecture.md) |
| [User guide](docs/user-guide.md) | [Adapters](docs/adapters.md) |
| [CLI reference](docs/cli-reference.md) | [Testing & evaluation](docs/testing-and-evaluation.md) |
| [Troubleshooting](docs/troubleshooting.md) | [Security model](docs/security-model.md) |
| [Development](docs/development.md) | [Backup & recovery](docs/backup-recovery.md) |
| [Limitations](docs/limitations.md) | [Compatibility](docs/compatibility.md) |

## Nguồn gốc và giấy phép

Khôi phục từ bản sao lưu Senior AI ngày 08/12/2026, source HEAD `d2ce1ec`. Tất cả 71 đường dẫn của snapshot được bảo tồn; README kỹ thuật ban đầu còn nguyên tại [README kỹ thuật gốc](README.en.md). Trang public chứa mã nguồn đã chuẩn hóa và hồ sơ kỹ thuật, không chứa dữ liệu cá nhân hoặc liên kết sao lưu riêng. Không thay đổi logic chương trình. Đã khắc phục một đường dẫn Windows cố định trong test tích hợp; lần kiểm tra Linux cuối **76/76 đạt**.

[MIT License](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)
