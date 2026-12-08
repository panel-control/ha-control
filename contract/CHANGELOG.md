1 - initial

1 - additive: new capability `sleep` (value-less write-only button, sibling of `refresh_screen`). Contract version stays 1.
Same entry: `sleep` commands expire after 30 s instead of 300 s.

1 - compatible (v1.2.0): the generated passphrase is 4 words instead of 5 (faster to type on the device; about 37.6 bits with the 674-word list, plus the per-IP lockout). Comparison is unchanged and does not count words, so devices paired with a 5-word passphrase keep working. Contract version stays 1.
