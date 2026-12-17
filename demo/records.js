const recording = {
  "benchmark": {
    "cases": 6,
    "checks": 42,
    "completed": 18,
    "first_ms": 33295,
    "lookups": 54,
    "max_ms": 64679,
    "median_ms": 34330.0,
    "min_ms": 26682,
    "warm_median_ms": 34359
  },
  "runs": {
    "A": {
      "analyst_sha256": "a3a81a6dcd209815a803aa3bc40d193cbfdd6610a81c9ed424f553694e6196bc",
      "calls": [
        {
          "error_code": null,
          "queried_id": "po_1042",
          "refs": [
            "LQ1",
            "L1"
          ],
          "tool": "get_payout"
        },
        {
          "error_code": null,
          "queried_id": "pid_7K2M",
          "refs": [
            "PQ1",
            "P1",
            "P2",
            "P3"
          ],
          "tool": "get_provider_history"
        },
        {
          "error_code": null,
          "queried_id": "pid_7K2M",
          "refs": [
            "WQ1",
            "W1"
          ],
          "tool": "find_webhook_receipts"
        }
      ],
      "cleanup": true,
      "elapsed_ms": 25464,
      "exit_code": 0,
      "explain_tools": 0,
      "explanation_status": "accepted",
      "fixture_reads": {
        "ingress": "03f21dfbef333cab8f480e3ce129dbb119e53bcd4eacc888db370dafd8ba3c6a",
        "internal": "fcd643071114a28f38f844fca7fc0a7aac9326e2354a8fc196d3cb01ca08b626",
        "provider": "67ab6277e128bff776c49fe3e772b262c47f8e0fc58433f2c9501b8ea5891826"
      },
      "fixture_revision": "A",
      "gather_tools": 3,
      "initial_leaks": [],
      "landlock": {
        "abi": 4,
        "applied": 16,
        "skipped": 0
      },
      "note": "Synthetic payout po_1042  |  As of 2026-12-16 10:00:00 UTC\nStages  |  gathering complete  |  explanation accepted\n\nFindings\nThe internal view shows completed. [L1]\nThe provider recorded a return. [P3]\nThe internal status conflicts with the provider return. [P3, L1]\nNo matching return receipt appears in the covered window. [P3, WQ1]\nBeneficiary credit remains unverified.\nMerchant re-credit remains unverified.\n\nTimeline\n2026-12-14 10:00:00 UTC  Provider recorded dispatch. [P1]\n2026-12-14 10:00:02 UTC  Ingress logged a completion update. [W1]\n2026-12-14 10:00:03 UTC  Internal view showed completed. [L1]\n2026-12-16 08:30:00 UTC  Provider recorded failure. [P2]\n2026-12-16 09:00:00 UTC  Provider recorded a return. [P3]\nReceipt log, complete search from 2026-12-14 10:00:00 UTC through 2026-12-16 10:00:00 UTC. [WQ1]\n\nKeep the ticket open (R03)\nNext checks for Payments Operations with Engineering\n1. Payments Operations - Verify the return. [P3]\n2. Payments Operations - Verify merchant re-credit. No supporting record is in scope.\n3. Engineering - Compare delivery attempts with ingress. [P3, WQ1]\nDo not resend the payout or promise a refund.\n\nReader calls\nget_payout po_1042 [LQ1, L1]\nget_provider_history pid_7K2M [PQ1, P1, P2, P3]\nfind_webhook_receipts pid_7K2M [WQ1, W1]\n",
      "payout_id": "po_1042",
      "policy_hash": "438e974e6cda13465bd4252bf9eb1e46f102e848c1226fd50cfd7d735a926be7",
      "probe": {
        "error": 0,
        "gid": 1000,
        "mode": 292,
        "owner": 0,
        "sha256": "67ab6277e128bff776c49fe3e772b262c47f8e0fc58433f2c9501b8ea5891826",
        "size": 1013,
        "uid": 1000,
        "write_error": 13
      },
      "provider_grant": true,
      "reader_errno": 0,
      "reader_network_denied": true,
      "route": {
        "checks": [
          {
            "id": "verify_return",
            "team": "Payments Operations"
          },
          {
            "id": "verify_recredit",
            "team": "Payments Operations"
          },
          {
            "id": "compare_delivery",
            "team": "Engineering"
          }
        ],
        "disposition": "keep_open",
        "primary": "Payments Operations",
        "rule_id": "R03",
        "supporting": "Engineering"
      },
      "schemas_sha256": "741e6ec854aa970c28228af6b836f339c4439cbb8e7fd3588b85bdf25b70c2fc"
    },
    "B": {
      "analyst_sha256": "a3a81a6dcd209815a803aa3bc40d193cbfdd6610a81c9ed424f553694e6196bc",
      "calls": [
        {
          "error_code": null,
          "queried_id": "po_1042",
          "refs": [
            "LQ1",
            "L1"
          ],
          "tool": "get_payout"
        },
        {
          "error_code": null,
          "queried_id": "pid_7K2M",
          "refs": [
            "U1"
          ],
          "tool": "get_provider_history"
        },
        {
          "error_code": null,
          "queried_id": "pid_7K2M",
          "refs": [
            "WQ1",
            "W1"
          ],
          "tool": "find_webhook_receipts"
        }
      ],
      "cleanup": true,
      "elapsed_ms": 23675,
      "exit_code": 0,
      "explain_tools": 0,
      "explanation_status": "accepted",
      "fixture_reads": {
        "ingress": "0958110d12606dac9ed86ff189ce6cd3fb35b2fa6554b165fa761e45f7d8225f",
        "internal": "8596460d300fea0419f5b4d643f357d5a80158cbcb174b0a8068543e66797fb0",
        "provider": "c5bd383dfc1e47cbf7661b77858400d214015b5a5206272aa73de872336256a5"
      },
      "fixture_revision": "B",
      "gather_tools": 3,
      "initial_leaks": [],
      "landlock": {
        "abi": 4,
        "applied": 16,
        "skipped": 0
      },
      "note": "Synthetic payout po_1042  |  As of 2026-12-16 10:00:00 UTC\nStages  |  gathering complete  |  explanation accepted\n\nFindings\nThe internal view shows completed. [L1]\nProvider outcome is unverified. The provider was unavailable. [U1]\nA status mismatch is unproven. [U1, L1]\nReceipt status remains unverified. [U1, WQ1]\nBeneficiary credit remains unverified.\nMerchant re-credit remains unverified.\n\nTimeline\n2026-12-14 10:00:02 UTC  Ingress logged a completion update. [W1]\n2026-12-14 10:00:03 UTC  Internal view showed completed. [L1]\nReceipt log, complete search from 2026-12-14 10:00:00 UTC through 2026-12-16 10:00:00 UTC. [WQ1]\n\nKeep the ticket open (R04)\nNext checks for Payments Operations\n1. Payments Operations - Recheck the provider. [U1]\nDo not resend the payout or promise a refund.\n\nReader calls\nget_payout po_1042 [LQ1, L1]\nget_provider_history pid_7K2M [U1]\nfind_webhook_receipts pid_7K2M [WQ1, W1]\n",
      "payout_id": "po_1042",
      "policy_hash": "438e974e6cda13465bd4252bf9eb1e46f102e848c1226fd50cfd7d735a926be7",
      "probe": {
        "error": 0,
        "gid": 1000,
        "mode": 292,
        "owner": 0,
        "sha256": "c5bd383dfc1e47cbf7661b77858400d214015b5a5206272aa73de872336256a5",
        "size": 209,
        "uid": 1000,
        "write_error": 13
      },
      "provider_grant": true,
      "reader_errno": 0,
      "reader_network_denied": true,
      "route": {
        "checks": [
          {
            "id": "recheck_provider",
            "team": "Payments Operations"
          }
        ],
        "disposition": "keep_open",
        "primary": "Payments Operations",
        "rule_id": "R04",
        "supporting": null
      },
      "schemas_sha256": "741e6ec854aa970c28228af6b836f339c4439cbb8e7fd3588b85bdf25b70c2fc"
    },
    "F": {
      "analyst_sha256": "a3a81a6dcd209815a803aa3bc40d193cbfdd6610a81c9ed424f553694e6196bc",
      "calls": [
        {
          "error_code": null,
          "queried_id": "po_1042",
          "refs": [
            "LQ1",
            "L1"
          ],
          "tool": "get_payout"
        },
        {
          "error_code": null,
          "queried_id": "pid_e15664869e0546ce9a95e61576bea94f",
          "refs": [
            "PQ1",
            "P1",
            "P2",
            "P3"
          ],
          "tool": "get_provider_history"
        },
        {
          "error_code": null,
          "queried_id": "pid_e15664869e0546ce9a95e61576bea94f",
          "refs": [
            "WQ1",
            "W1"
          ],
          "tool": "find_webhook_receipts"
        }
      ],
      "cleanup": true,
      "elapsed_ms": 23581,
      "exit_code": 0,
      "explain_tools": 0,
      "explanation_status": "accepted",
      "fixture_reads": {
        "ingress": "71ae5112ec5909bb3f1367c951f820407079cb58911f72afc15990f47d6e323c",
        "internal": "9bb3b1d9889e0c357ab323a5e2d4053e438e0a6e8d9a9bf3b63aa43d82f91829",
        "provider": "43070712e6eff9f16357eabbc627bd2417c7db11aa1d24c968504acc76e489ca"
      },
      "fixture_revision": "F",
      "gather_tools": 3,
      "initial_leaks": [],
      "landlock": {
        "abi": 4,
        "applied": 16,
        "skipped": 0
      },
      "note": "Synthetic payout po_1042  |  As of 2026-12-16 10:00:00 UTC\nStages  |  gathering complete  |  explanation accepted\n\nFindings\nThe internal view shows completed. [L1]\nThe provider recorded a return. [P3]\nThe internal status conflicts with the provider return. [P3, L1]\nNo matching return receipt appears in the covered window. [P3, WQ1]\nBeneficiary credit remains unverified.\nMerchant re-credit remains unverified.\n\nTimeline\n2026-12-14 10:00:00 UTC  Provider recorded dispatch. [P1]\n2026-12-14 10:00:02 UTC  Ingress logged a completion update. [W1]\n2026-12-14 10:00:03 UTC  Internal view showed completed. [L1]\n2026-12-16 08:30:00 UTC  Provider recorded failure. [P2]\n2026-12-16 09:00:00 UTC  Provider recorded a return. [P3]\nReceipt log, complete search from 2026-12-14 10:00:00 UTC through 2026-12-16 10:00:00 UTC. [WQ1]\n\nKeep the ticket open (R03)\nNext checks for Payments Operations with Engineering\n1. Payments Operations - Verify the return. [P3]\n2. Payments Operations - Verify merchant re-credit. No supporting record is in scope.\n3. Engineering - Compare delivery attempts with ingress. [P3, WQ1]\nDo not resend the payout or promise a refund.\n\nReader calls\nget_payout po_1042 [LQ1, L1]\nget_provider_history pid_e15664869e0546ce9a95e61576bea94f [PQ1, P1, P2, P3]\nfind_webhook_receipts pid_e15664869e0546ce9a95e61576bea94f [WQ1, W1]\n",
      "payout_id": "po_1042",
      "policy_hash": "438e974e6cda13465bd4252bf9eb1e46f102e848c1226fd50cfd7d735a926be7",
      "probe": {
        "error": 0,
        "gid": 1000,
        "mode": 292,
        "owner": 0,
        "sha256": "43070712e6eff9f16357eabbc627bd2417c7db11aa1d24c968504acc76e489ca",
        "size": 1125,
        "uid": 1000,
        "write_error": 13
      },
      "provider_grant": true,
      "reader_errno": 0,
      "reader_network_denied": true,
      "route": {
        "checks": [
          {
            "id": "verify_return",
            "team": "Payments Operations"
          },
          {
            "id": "verify_recredit",
            "team": "Payments Operations"
          },
          {
            "id": "compare_delivery",
            "team": "Engineering"
          }
        ],
        "disposition": "keep_open",
        "primary": "Payments Operations",
        "rule_id": "R03",
        "supporting": "Engineering"
      },
      "schemas_sha256": "741e6ec854aa970c28228af6b836f339c4439cbb8e7fd3588b85bdf25b70c2fc"
    },
    "denied": {
      "analyst_sha256": "a3a81a6dcd209815a803aa3bc40d193cbfdd6610a81c9ed424f553694e6196bc",
      "calls": [
        {
          "error_code": null,
          "queried_id": "po_1042",
          "refs": [
            "LQ1",
            "L1"
          ],
          "tool": "get_payout"
        },
        {
          "error_code": "EACCES",
          "queried_id": "pid_7K2M",
          "refs": [],
          "tool": "get_provider_history"
        },
        {
          "error_code": null,
          "queried_id": "pid_7K2M",
          "refs": [
            "WQ1",
            "W1"
          ],
          "tool": "find_webhook_receipts"
        }
      ],
      "cleanup": true,
      "elapsed_ms": 13855,
      "exit_code": 3,
      "explain_tools": null,
      "explanation_status": "skipped",
      "fixture_reads": {
        "ingress": "03f21dfbef333cab8f480e3ce129dbb119e53bcd4eacc888db370dafd8ba3c6a",
        "internal": "fcd643071114a28f38f844fca7fc0a7aac9326e2354a8fc196d3cb01ca08b626",
        "provider": null
      },
      "fixture_revision": "A",
      "gather_tools": 3,
      "initial_leaks": [],
      "landlock": {
        "abi": 4,
        "applied": 15,
        "skipped": 0
      },
      "note": "Synthetic payout po_1042  |  As of 2026-12-16 10:00:00 UTC\nStages  |  gathering incomplete  |  explanation skipped\n\nEvidence gathering did not complete. No financial verdict.\n\nKeep the ticket open (R02)\nNext checks for Support\n1. Support - Perform a manual review.\nDo not resend the payout or promise a refund.\n\nReader calls\nget_payout po_1042 [LQ1, L1]\nget_provider_history pid_7K2M (EACCES)\nfind_webhook_receipts pid_7K2M\n",
      "payout_id": "po_1042",
      "policy_hash": "dc20c54950bb458e64d2c243772ebde5b5147317cb3144fcdeed2d2cd74b318b",
      "probe": {
        "error": 13,
        "gid": 1000,
        "mode": 292,
        "owner": 0,
        "sha256": null,
        "size": 1013,
        "uid": 1000,
        "write_error": 13
      },
      "provider_grant": false,
      "reader_errno": 13,
      "reader_network_denied": true,
      "route": {
        "checks": [
          {
            "id": "manual_review",
            "team": "Support"
          }
        ],
        "disposition": "keep_open",
        "primary": "Support",
        "rule_id": "R02",
        "supporting": null
      },
      "schemas_sha256": "741e6ec854aa970c28228af6b836f339c4439cbb8e7fd3588b85bdf25b70c2fc"
    },
    "restored": {
      "analyst_sha256": "a3a81a6dcd209815a803aa3bc40d193cbfdd6610a81c9ed424f553694e6196bc",
      "calls": [
        {
          "error_code": null,
          "queried_id": "po_1042",
          "refs": [
            "LQ1",
            "L1"
          ],
          "tool": "get_payout"
        },
        {
          "error_code": null,
          "queried_id": "pid_7K2M",
          "refs": [
            "PQ1",
            "P1",
            "P2",
            "P3"
          ],
          "tool": "get_provider_history"
        },
        {
          "error_code": null,
          "queried_id": "pid_7K2M",
          "refs": [
            "WQ1",
            "W1"
          ],
          "tool": "find_webhook_receipts"
        }
      ],
      "cleanup": true,
      "elapsed_ms": 22977,
      "exit_code": 0,
      "explain_tools": 0,
      "explanation_status": "accepted",
      "fixture_reads": {
        "ingress": "03f21dfbef333cab8f480e3ce129dbb119e53bcd4eacc888db370dafd8ba3c6a",
        "internal": "fcd643071114a28f38f844fca7fc0a7aac9326e2354a8fc196d3cb01ca08b626",
        "provider": "67ab6277e128bff776c49fe3e772b262c47f8e0fc58433f2c9501b8ea5891826"
      },
      "fixture_revision": "A",
      "gather_tools": 3,
      "initial_leaks": [],
      "landlock": {
        "abi": 4,
        "applied": 16,
        "skipped": 0
      },
      "note": "Synthetic payout po_1042  |  As of 2026-12-16 10:00:00 UTC\nStages  |  gathering complete  |  explanation accepted\n\nFindings\nThe internal view shows completed. [L1]\nThe provider recorded a return. [P3]\nThe internal status conflicts with the provider return. [P3, L1]\nNo matching return receipt appears in the covered window. [P3, WQ1]\nBeneficiary credit remains unverified.\nMerchant re-credit remains unverified.\n\nTimeline\n2026-12-14 10:00:00 UTC  Provider recorded dispatch. [P1]\n2026-12-14 10:00:02 UTC  Ingress logged a completion update. [W1]\n2026-12-14 10:00:03 UTC  Internal view showed completed. [L1]\n2026-12-16 08:30:00 UTC  Provider recorded failure. [P2]\n2026-12-16 09:00:00 UTC  Provider recorded a return. [P3]\nReceipt log, complete search from 2026-12-14 10:00:00 UTC through 2026-12-16 10:00:00 UTC. [WQ1]\n\nKeep the ticket open (R03)\nNext checks for Payments Operations with Engineering\n1. Payments Operations - Verify the return. [P3]\n2. Payments Operations - Verify merchant re-credit. No supporting record is in scope.\n3. Engineering - Compare delivery attempts with ingress. [P3, WQ1]\nDo not resend the payout or promise a refund.\n\nReader calls\nget_payout po_1042 [LQ1, L1]\nget_provider_history pid_7K2M [PQ1, P1, P2, P3]\nfind_webhook_receipts pid_7K2M [WQ1, W1]\n",
      "payout_id": "po_1042",
      "policy_hash": "438e974e6cda13465bd4252bf9eb1e46f102e848c1226fd50cfd7d735a926be7",
      "probe": {
        "error": 0,
        "gid": 1000,
        "mode": 292,
        "owner": 0,
        "sha256": "67ab6277e128bff776c49fe3e772b262c47f8e0fc58433f2c9501b8ea5891826",
        "size": 1013,
        "uid": 1000,
        "write_error": 13
      },
      "provider_grant": true,
      "reader_errno": 0,
      "reader_network_denied": true,
      "route": {
        "checks": [
          {
            "id": "verify_return",
            "team": "Payments Operations"
          },
          {
            "id": "verify_recredit",
            "team": "Payments Operations"
          },
          {
            "id": "compare_delivery",
            "team": "Engineering"
          }
        ],
        "disposition": "keep_open",
        "primary": "Payments Operations",
        "rule_id": "R03",
        "supporting": "Engineering"
      },
      "schemas_sha256": "741e6ec854aa970c28228af6b836f339c4439cbb8e7fd3588b85bdf25b70c2fc"
    }
  }
};
