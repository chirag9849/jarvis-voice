"""The stand-in tools that the control mode tests give Claude. They weigh nothing and touch nothing, so the gate's
table (jarvis.control_gate.TOOLS) learns their names here; a real tool that is missing there asks."""
from jarvis import control_gate

control_gate.TOOLS.update(dict.fromkeys("readit mail boom reply press send code tap mute shut".split(), control_gate.PER_STEP))
