# Use the Windows certificate store for HTTPS (urllib, websockets): Python's own bundle can miss
# the issuer on some PCs ("CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate",
# Spotify on the new sim PC, Dec 2026). Optional, so Tiger still starts without the package.
try:
    import truststore as _truststore
    _truststore.inject_into_ssl()
except ImportError:
    pass
