# Source provenance and verification

Senior AI / UASE 0.1.0 was restored from an existing source snapshot and prepared for public distribution in December 2026. The source snapshot contained all 71 tracked project files. The public repository is a clean publication; private backup records and previous private repository history are not distributed.

The original application logic is preserved. An integration test previously assumed a Windows-only virtual environment path; it now resolves the console entry point from the active interpreter on Windows or POSIX without changing its assertions.

The restored baseline was tested on Linux (Python 3.12): 76 tests passed. The initial GitHub Actions matrix passed four configurations (Windows and Ubuntu, Python 3.12 and 3.13). The current public CI result is visible from the workflow badge and Actions tab.

The public preparation adds documentation, a local example, project participation guidelines, and package metadata. No private credentials, backups, user data or historical workspace paths are included. The original source backup and history are retained privately by the project owner.

For application recovery (rather than repository backup), follow [Backup & recovery](../backup-recovery.md). To understand what is not established by tests, see [Limitations](../limitations.md).
