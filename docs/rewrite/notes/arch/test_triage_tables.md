### Totals (test_*.py files only)

| dir | test files | lines | median mock/100L | e2e | integ | contract | real% (e2e+integ+contract) | prop | src_read | mock_heavy | unit | priv-ref files |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| ALL tests+evals | 9292 | 1931006 | 1.8 | 291 | 1024 | 197 | 16% | 5 | 15 | 3302 | 4458 | 5276 |

### Per top-level directory

| dir | test files | lines | median mock/100L | e2e | integ | contract | real% (e2e+integ+contract) | prop | src_read | mock_heavy | unit | priv-ref files |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| tests/hermes_cli | 2321 | 498739 | 2.5 | 63 | 159 | 1 | 10% | 1 | 6 | 1067 | 1024 | 1594 |
| tests/gateway | 2243 | 439951 | 1.9 | 90 | 261 | 0 | 16% | 1 | 4 | 626 | 1261 | 1066 |
| tests/agent | 1382 | 309541 | 1.7 | 1 | 114 | 1 | 8% | 0 | 0 | 501 | 765 | 912 |
| tests/tools | 623 | 153785 | 2.3 | 2 | 33 | 4 | 6% | 1 | 0 | 322 | 261 | 475 |
| tests/tui_gateway | 453 | 99345 | 3.6 | 3 | 23 | 0 | 6% | 0 | 1 | 288 | 138 | 361 |
| tests/persistence_sqlite | 384 | 61366 | 0.0 | 0 | 153 | 48 | 52% | 0 | 0 | 40 | 143 | 176 |
| tests/scripts | 237 | 52100 | 0.0 | 28 | 66 | 0 | 40% | 0 | 3 | 20 | 120 | 37 |
| tests/cron | 218 | 44216 | 3.7 | 1 | 7 | 0 | 4% | 0 | 0 | 121 | 89 | 182 |
| tests/plugins | 183 | 39956 | 1.7 | 1 | 12 | 0 | 7% | 1 | 1 | 59 | 109 | 87 |
| tests/contracts | 181 | 36116 | 0.0 | 0 | 11 | 143 | 85% | 0 | 0 | 4 | 23 | 2 |
| tests/pm | 180 | 31852 | 2.1 | 4 | 20 | 0 | 13% | 0 | 0 | 53 | 103 | 88 |
| tests/e2e | 177 | 35357 | 0.0 | 79 | 48 | 0 | 72% | 0 | 0 | 2 | 48 | 10 |
| tests/acp_adapter | 96 | 12571 | 1.1 | 3 | 11 | 0 | 15% | 0 | 0 | 18 | 64 | 21 |
| tests/approval | 90 | 16223 | 0.3 | 0 | 7 | 0 | 8% | 0 | 0 | 29 | 54 | 52 |
| tests/terminal_backends | 77 | 16478 | 2.0 | 0 | 9 | 0 | 12% | 0 | 0 | 28 | 40 | 49 |
| tests/ci | 73 | 15183 | 0.0 | 0 | 25 | 0 | 34% | 0 | 0 | 5 | 43 | 6 |
| tests/(root files) | 68 | 13362 | 1.2 | 5 | 8 | 0 | 19% | 0 | 0 | 16 | 39 | 28 |
| tests/browser | 39 | 9101 | 4.4 | 0 | 7 | 0 | 18% | 0 | 0 | 22 | 10 | 31 |
| tests/skills | 38 | 5721 | 0.0 | 1 | 5 | 0 | 16% | 0 | 0 | 9 | 23 | 0 |
| tests/speech | 36 | 11489 | 5.9 | 0 | 1 | 0 | 3% | 0 | 0 | 26 | 9 | 28 |
| tests/docker | 34 | 3563 | 0.0 | 8 | 17 | 0 | 74% | 0 | 0 | 0 | 9 | 1 |
| tests/bots | 30 | 4745 | 2.2 | 0 | 2 | 0 | 7% | 0 | 0 | 15 | 13 | 20 |
| tests/providers | 27 | 4190 | 1.4 | 0 | 6 | 0 | 22% | 0 | 0 | 11 | 10 | 15 |
| tests/utils | 22 | 3671 | 0.0 | 0 | 4 | 0 | 18% | 1 | 0 | 3 | 14 | 5 |
| tests/computer_use | 11 | 1351 | 8.1 | 0 | 0 | 0 | 0% | 0 | 0 | 8 | 3 | 7 |
| tests/hermes_platform | 11 | 1736 | 1.5 | 0 | 2 | 0 | 18% | 0 | 0 | 1 | 8 | 4 |
| tests/docs_site | 9 | 1949 | 0.3 | 0 | 1 | 0 | 11% | 0 | 0 | 1 | 7 | 0 |
| tests/neutral | 7 | 700 | 0.0 | 0 | 2 | 0 | 29% | 0 | 0 | 0 | 5 | 4 |
| tests/conformance | 6 | 1250 | 0.0 | 0 | 5 | 0 | 83% | 0 | 0 | 0 | 1 | 0 |
| tests/monitoring | 6 | 744 | 1.4 | 0 | 0 | 0 | 0% | 0 | 0 | 2 | 4 | 4 |
| tests/fixtures | 5 | 304 | 0.0 | 1 | 2 | 0 | 60% | 0 | 0 | 0 | 2 | 2 |
| tests/secret_sources | 4 | 995 | 2.0 | 0 | 0 | 0 | 0% | 0 | 0 | 1 | 3 | 4 |
| tests/verify | 4 | 918 | 0.2 | 0 | 1 | 0 | 25% | 0 | 0 | 1 | 2 | 1 |
| tests/evals | 3 | 117 | 2.6 | 0 | 0 | 0 | 0% | 0 | 0 | 0 | 3 | 0 |
| tests/hermes_agent | 3 | 348 | 3.9 | 0 | 0 | 0 | 0% | 0 | 0 | 1 | 2 | 0 |
| tests/desktop | 2 | 234 | 0.4 | 0 | 1 | 0 | 50% | 0 | 0 | 0 | 1 | 0 |
| tests/session_rules | 2 | 102 | 0.0 | 0 | 0 | 0 | 0% | 0 | 0 | 0 | 2 | 1 |
| tests/dashboard | 1 | 133 | 0.0 | 0 | 0 | 0 | 0% | 0 | 0 | 1 | 0 | 1 |
| tests/installation | 1 | 85 | 0.0 | 1 | 0 | 0 | 100% | 0 | 0 | 0 | 0 | 0 |
| tests/integration | 1 | 112 | 4.5 | 0 | 0 | 0 | 0% | 0 | 0 | 0 | 1 | 1 |
| tests/perf_guards | 1 | 80 | 1.2 | 0 | 0 | 0 | 0% | 0 | 0 | 0 | 1 | 0 |
| tests/security | 1 | 1041 | 0.4 | 0 | 0 | 0 | 0% | 0 | 0 | 1 | 0 | 1 |
| evals/compaction | 1 | 98 | 3.1 | 0 | 0 | 0 | 0% | 0 | 0 | 0 | 1 | 0 |
| evals/postmortem | 1 | 88 | 0.0 | 0 | 1 | 0 | 100% | 0 | 0 | 0 | 0 | 0 |

### Second-level directories with >= 40 test files

| dir | test files | lines | median mock/100L | e2e | integ | contract | real% (e2e+integ+contract) | prop | src_read | mock_heavy | unit | priv-ref files |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| tests/hermes_cli/(files) | 2293 | 492494 | 2.6 | 63 | 153 | 1 | 9% | 1 | 6 | 1061 | 1008 | 1578 |
| tests/gateway/(files) | 2147 | 415521 | 1.9 | 90 | 247 | 0 | 16% | 1 | 4 | 604 | 1201 | 1018 |
| tests/agent/(files) | 1255 | 286061 | 1.7 | 1 | 104 | 1 | 8% | 0 | 0 | 466 | 683 | 834 |
| tests/tools/(files) | 607 | 149185 | 2.4 | 2 | 32 | 4 | 6% | 1 | 0 | 314 | 254 | 460 |
| tests/tui_gateway/(files) | 449 | 99080 | 3.6 | 3 | 23 | 0 | 6% | 0 | 1 | 287 | 135 | 359 |
| tests/cron/(files) | 218 | 44216 | 3.7 | 1 | 7 | 0 | 4% | 0 | 0 | 121 | 89 | 182 |
| tests/pm/(files) | 180 | 31852 | 2.1 | 4 | 20 | 0 | 13% | 0 | 0 | 53 | 103 | 88 |
| tests/e2e/core | 172 | 34656 | 0.0 | 79 | 48 | 0 | 74% | 0 | 0 | 2 | 43 | 8 |
| tests/scripts/(files) | 167 | 42402 | 0.0 | 17 | 48 | 0 | 39% | 0 | 3 | 20 | 79 | 37 |
| tests/persistence_sqlite/core | 132 | 27329 | 1.0 | 0 | 55 | 1 | 42% | 0 | 0 | 29 | 47 | 92 |
| tests/acp_adapter/(files) | 96 | 12571 | 1.1 | 3 | 11 | 0 | 15% | 0 | 0 | 18 | 64 | 21 |
| tests/approval/(files) | 90 | 16223 | 0.3 | 0 | 7 | 0 | 8% | 0 | 0 | 29 | 54 | 52 |
| tests/terminal_backends/(files) | 77 | 16478 | 2.0 | 0 | 9 | 0 | 12% | 0 | 0 | 28 | 40 | 49 |
| tests/gateway/relay | 71 | 15465 | 0.3 | 0 | 12 | 0 | 17% | 0 | 0 | 12 | 47 | 29 |
| tests/ci/(files) | 70 | 14141 | 0.0 | 0 | 25 | 0 | 36% | 0 | 0 | 5 | 40 | 6 |
| tests/contracts/conversation | 68 | 15088 | 0.0 | 0 | 0 | 59 | 87% | 0 | 0 | 0 | 9 | 2 |
| tests/(files) | 68 | 13362 | 1.2 | 5 | 8 | 0 | 19% | 0 | 0 | 16 | 39 | 28 |
| tests/plugins/platforms | 66 | 10433 | 1.9 | 0 | 5 | 0 | 8% | 1 | 0 | 28 | 32 | 28 |
| tests/persistence_sqlite/conversation | 58 | 4816 | 0.0 | 0 | 26 | 15 | 71% | 0 | 0 | 2 | 15 | 11 |
| tests/plugins/(files) | 51 | 13149 | 2.1 | 0 | 4 | 0 | 8% | 0 | 1 | 10 | 36 | 21 |
| tests/persistence_sqlite/conversation_store | 47 | 10726 | 0.0 | 0 | 28 | 3 | 66% | 0 | 0 | 2 | 14 | 21 |
| tests/agent/subagents | 43 | 6150 | 2.1 | 0 | 3 | 0 | 7% | 0 | 0 | 15 | 25 | 38 |

### Signal counts over test files

backend_contract=291 spawns_hermes=359 spawns_python=710 pty=33 server=1236 asgi_client=336 sqlite_file=1015 temp_home=2725 hypothesis=0 seeded_property=6 docker=194 source_read=28 live=1 allow_network=7 platforms=1281 spawns_hermes_indirect=154

non-test .py (conftest/helpers/fakes): 688 files, 106871 lines
