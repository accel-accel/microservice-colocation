# CloudLab / kind comparison

Same names represent different two/three-worker layouts. CloudLab pilot uses 1 user/5s warmup/20s window; historical kind uses 5 users/60s/300s and three repeats. These are descriptive measurements; do not attribute differences to platform alone.

| placement | class | extra RTT | CloudLab mean ms | CloudLab runs | kind mean ms |
|---|---|---:|---:|---:|---:|
| colocate | BrowseProductUser | 0 | 39.389 | 1 | 3.908 |
| colocate | BrowseProductUser | 10 | 49.758 | 1 | 3.999 |
| colocate | CheckoutUser | 0 | 91.505 | 1 | 9.776 |
| colocate | CheckoutUser | 10 | 168.468 | 1 | 90.428 |
| colocate | ViewCartUser | 0 | 27.546 | 1 | 3.682 |
| colocate | ViewCartUser | 10 | 23.469 | 1 | 3.866 |
| spread | BrowseProductUser | 0 | 32.952 | 1 | 4.199 |
| spread | BrowseProductUser | 5 | 89.468 | 1 | 69.689 |
| spread | BrowseProductUser | 10 | 147.557 | 1 | 134.735 |
| spread | CheckoutUser | 0 | 81.318 | 1 | 9.804 |
| spread | CheckoutUser | 5 | 253.420 | 1 | 196.713 |
| spread | CheckoutUser | 10 | 406.625 | 1 | 383.136 |
| spread | ViewCartUser | 0 | 23.436 | 1 | 3.850 |
| spread | ViewCartUser | 5 | 78.879 | 1 | 64.332 |
| spread | ViewCartUser | 10 | 132.522 | 1 | 124.426 |
