"""One module per platform for `test_platform_capabilities_vs_main.py`: each defines `PLATFORM`, `CASES`
(capability -> what the case does; the ledger reads these keys) and `RIG` (`harness.Rig`). `harness`
holds the case shape, the rewrite's driver and the code that drives `main`'s adapter."""
