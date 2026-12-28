| Case / 场景 | Runs | PUT attempted | Forwarded | Committed | errno | First GET max s | All GET max s |
|---|---:|---:|---:|---:|---|---:|---:|
| disconnect | 3 | 3 | 0 | 0 | 5 | 0.004 | 0.014 |
| lost | 3 | 3 | 3 | 3 | 5 | 0.004 | 0.014 |
| full | 3 | 0 | 0 | 0 | 28 | 0.003 | 0.014 |
| revoke | 3 | 3 | 3 | 0 | 13 | 0.005 | 0.015 |
| crash | 3 | 3 | 3 | 3 | 0 | 0.004 | 0.013 |
| rename-before | 3 | 3 | 3 | 3 | 103 | 0.004 | 0.014 |
| rename-race | 3 | 3 | 3 | 3 | 5 | 0.004 | 0.013 |
| outage3 | 3 | 3 | 3 | 3 | 0 | 0.206 | 0.783 |
| outage2 | 3 | 3 | 3 | 0 | 5 | 0.306 | 6.903 |
