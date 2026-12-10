UPDATE checks
SET response_ms = ROUND(dns_ms + connect_ms + tls_ms + ttfb_ms, 1)
WHERE dns_ms + connect_ms + tls_ms + ttfb_ms IS NOT NULL;
