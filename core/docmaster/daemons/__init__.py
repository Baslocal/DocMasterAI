"""Long-running DocMaster service daemons.

Each maps to a systemd unit in the Phase 4 topology:
  * sentinel_daemon  -> dm-sentinel.service (health snapshots + watchdog)
  * bridge_daemon    -> dm-bridge.service   (filesystem drop + connectors)
  * insights_daemon  -> dm-insights.service (v1.1 analytics indexer)
  * vault_daemon     -> dm-vault.service    (license validation + key warm)
"""
