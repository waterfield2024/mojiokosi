"""Verified 3D-Speaker exports and the model ID stored in voice profiles."""
import hashlib
from pathlib import Path


# The re-export changed only ONNX producer_version (2.4.1 -> 2.14.1).
# The graph, weights and preprocessing are byte-identical. Keep the original
# ID so profiles and corrections work across fresh installs and old backups.
PROFILE_ID = '1a331345f04805badbb495c775a6ddffcdd1a732567d5ec8b3d5749e3c7a5e4b'
EMBEDDING_DIGESTS = (
    PROFILE_ID,
    'f1ee61be04000b50392a63442e5dd9feaea7e81dddd494d3647cf1c3d88a1498',
)


def model_signature(model):
    with Path(model).open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    return PROFILE_ID if digest in EMBEDDING_DIGESTS else digest
