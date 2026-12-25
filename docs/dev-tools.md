# Công cụ hỗ trợ phát triển

Đây là công cụ cho người phát triển, không phải dependency của `uase`.

## AgentShield (quét cấu hình agent)

CI chạy `.github/workflows/agentshield.yml` trên pull request, chỉ báo cáo, không làm đỏ build.
Khi nâng phiên bản, hãy đổi commit SHA sau khi đã xem thay đổi.

Chạy tại máy (cần Node.js): `npx ecc-agentshield@1.6.0 scan --path .`

Không dùng `--fix` nếu chưa commit công việc đang làm. `--opus` gọi API và tốn phí.

## claude-swarm (nhiều agent song song)

Dự án còn ở mức alpha. Chạy thật cần `ANTHROPIC_API_KEY` và **tốn phí API**, tách riêng với gói thuê bao.
Cấu hình: `.claude/swarm.yaml` (ngân sách 1 USD). Chưa được chạy thử trong repo này.

```bash
python -m venv .venv-swarm            # môi trường riêng
.venv-swarm/Scripts/activate          # Windows; Linux/macOS: source .venv-swarm/bin/activate
pip install claude-swarm==0.2.0 pyyaml
claude-swarm --demo                   # xem thử, không cần API key
claude-swarm --dry-run "Review src/uase/security"
```

Không ghi API key vào file trong repo.
