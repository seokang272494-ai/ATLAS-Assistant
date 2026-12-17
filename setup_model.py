from pathlib import Path
from faster_whisper import WhisperModel
import os
base=Path(__file__).resolve().parent
print('Downloading multilingual Whisper small model (one time, about 500 MB)...', flush=True)
WhisperModel('small',device='cpu',compute_type='int8',download_root=str(base/'models'),cpu_threads=max(1,min(6,(os.cpu_count() or 2)//2)))
print('Speech model ready.',flush=True)
