"""Start an isolated PipeWire filter client. WirePlumber routes the default microphone."""
import os
from pathlib import Path

threshold = Path(__file__).with_name('threshold')
db = int(threshold.read_text())
if not -80 <= db <= -1:
    raise ValueError("Threshold outside -80…-1 dBFS")
config = Path(os.environ['XDG_RUNTIME_DIR'])/'mirror-gate.conf'
config.write_text("""
context.spa-libs = {
    audio.convert.* = audioconvert/libspa-audioconvert
    support.* = support/libspa-support
}
context.modules = [
    { name = libpipewire-module-rt flags = [ ifexists nofail ] }
    { name = libpipewire-module-protocol-native }
    { name = libpipewire-module-client-node }
    { name = libpipewire-module-adapter }
    { name = libpipewire-module-filter-chain
      args = {
        node.description = "Mirror Noise Gate"
        filter.graph = {
            nodes = [
                { type = builtin name = gate label = noisegate
                  control = {
                    "Open Threshold" = LEVEL
                    "Close Threshold" = LEVEL
                    "Attack (s)" = 0.003
                    "Hold (s)" = 0.12
                    "Release (s)" = 0.06
                  }
                }
            ]
        }
        audio.position = [ FL FR ]
        capture.props = { node.name = mirror.gate.input node.passive = true }
        playback.props = {
            node.name = mirror.gate
            media.class = Audio/Source
            filter.smart = true
            filter.smart.name = mirror-gate
            priority.session = 1
        }
      }
    }
]
""".replace('LEVEL',f'{10**(db/20):.9f}'))
os.execl('/usr/bin/pipewire','pipewire','-c',str(config))
