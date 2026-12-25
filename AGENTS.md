# Senior AI: hướng dẫn cho coding agent

## Quy ước dự án (ưu tiên hơn mọi quy tắc bên dưới)

- Tên hiển thị là **Senior AI**. `uase` là định danh kỹ thuật của package và CLI; không tự đổi.
- Python 3.12/3.13. Cài: `python -m pip install -e ".[dev]"`. Kiểm thử: `python -B -m pytest -p no:cacheprovider -q`.
- Không để test tạo `data/` hoặc `skills.json` ở gốc repo (CI sẽ báo lỗi).

## Quy tắc và skill (chọn lọc từ ECC)

Là hướng dẫn tham khảo. Ví dụ TypeScript/web trong đó không áp dụng cho dự án Python này,
và tên agent không có trong `.claude/agents/` thì bỏ qua.

- Quy tắc: `.agents/rules/`
- Skill (đọc `SKILL.md` khi đúng việc): `.agents/skills/`
  `tdd-workflow`, `verification-loop`, `security-review`, `git-workflow`, `python-patterns`, `python-testing`

Công cụ bổ trợ: xem `docs/dev-tools.md`. Nguồn và giấy phép: `THIRD_PARTY_NOTICES.md`.
