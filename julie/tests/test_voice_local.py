import unittest

import numpy as np

from julie.voice.listener import select_input_device, to_whisper_audio


class FakeAudio:
    devices = [
        {"name": "Stereo Mix", "maxInputChannels": 2, "defaultSampleRate": 48000},
        {"name": "Microphone", "maxInputChannels": 1, "defaultSampleRate": 44100},
    ]

    def get_device_count(self):
        return len(self.devices)

    def get_device_info_by_index(self, index):
        return self.devices[index]

    def is_format_supported(self, sample_rate, **kwargs):
        if kwargs["input_device"] == 1 and sample_rate == 44100:
            return True
        raise ValueError("Unsupported rate")


class VoiceLocalTestCase(unittest.TestCase):
    def test_picks_microphone_at_supported_rate(self):
        self.assertEqual(select_input_device(FakeAudio()), (1, 44100))

    def test_resamples_one_second_to_whisper_rate(self):
        samples = np.zeros(44100, dtype=np.int16)
        converted = to_whisper_audio(samples, 44100)
        self.assertEqual(converted.dtype, np.float32)
        self.assertEqual(len(converted), 16000)


if __name__ == "__main__":
    unittest.main()
