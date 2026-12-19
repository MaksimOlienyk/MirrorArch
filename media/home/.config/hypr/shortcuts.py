"""Show current Hyprland bindings without dispatching the selected action."""
import html
import json
from pathlib import Path
import subprocess
import sys

def query(*args):
    return json.loads(subprocess.check_output(['hyprctl', '-j', *args]))

# These callbacks have no readable description in Hyprland's IPC response.
ACTIONS = {
    'Win + Q': 'Open terminal · Kitty', 'Win + R': 'Open app launcher · Wofi',
    'Win + P': 'Show keyboard shortcuts', 'Win + E': 'Open file manager · Thunar',
    'Win + F': 'Open Firefox', 'Win + L': 'Lock screen', 'Win + M': 'Log out',
    'Win + C': 'Close active window', 'Win + I': 'Toggle fullscreen',
    'Win + J': 'Toggle split · Dwindle only', 'Win + S': 'Screenshot a region',
    'Win + =': 'Save recent clip · ReplayGlass', 'Win + O': 'Start or stop recording · ReplayGlass',
    'Win + Shift + O': 'Show or hide OBS', 'Win + Shift + S': 'Send window to scratchpad',
    'Win + Scroll down': 'Next occupied workspace', 'Win + Scroll up': 'Previous occupied workspace',
    'Win + Left drag': 'Move window with mouse', 'Win + Right drag': 'Resize window with mouse',
}
MEDIA = {
    'XF86AudioRaiseVolume': ('Volume up', 'Raise volume by 5%'),
    'XF86AudioLowerVolume': ('Volume down', 'Lower volume by 5%'),
    'XF86AudioMute': ('Mute', 'Mute or unmute speakers'),
    'XF86Launch6': ('Mic mute', 'Mute or unmute microphone · XF86Launch6'),
    'XF86MonBrightnessUp': ('Brightness up', 'Increase brightness by 5%'),
    'XF86MonBrightnessDown': ('Brightness down', 'Decrease brightness by 5%'),
    'XF86AudioNext': ('Next', 'Next track'), 'XF86AudioPrev': ('Previous', 'Previous track'),
    'XF86AudioPause': ('Pause', 'Play or pause media'), 'XF86AudioPlay': ('Play', 'Play or pause media'),
}
KEYS = {'mouse_down':'Scroll down','mouse_up':'Scroll up','mouse:272':'Left drag',
        'mouse:273':'Right drag','equal':'=', 'Escape':'Esc', 'code:55':'V'}
MODS = [(64,'Win'), (4,'Ctrl'), (8,'Alt'), (1,'Shift'), (2,'Caps'), (16,'Mod2'), (32,'Mod3'), (128,'Mod5')]

def explain(b):
    key = b['key'] or 'code:' + str(b['keycode'])
    mods = [label for mask,label in MODS if b['modmask'] & mask]
    label = KEYS.get(key, key.capitalize() if key.islower() else key)
    combo = ' + '.join(mods + [label])
    sub = b.get('submap')
    if sub == 'move-window':
        return 'Win + V + ' + label, 'Finish moving window' if key == 'Escape' else 'Move window ' + key
    if sub:
        combo = sub + ' · ' + combo
    if not mods and not sub and key in MEDIA:
        return MEDIA[key]
    desc = b.get('description') or ACTIONS.get(combo)
    if not desc and not sub and key.isdigit() and mods in (['Win'], ['Win','Shift']):
        desc = ('Switch to workspace ' if len(mods)==1 else 'Move window to workspace ') + str(int(key) or 10)
    if combo == 'Win + V':
        desc = 'Hold V to move · Release V to drop'
    if not desc and mods == ['Win'] and key in ('left','right'):
        desc = 'Focus window ' + key
    return combo, desc or b['dispatcher']

def compact(items):
    # Collapse complete groups only. Missing or reassigned keys stay visible individually.
    groups = []
    for prefix, action in [('Win + ', 'Switch to workspace'), ('Win + Shift + ', 'Move window to workspace')]:
        digits = [(prefix + str(i % 10), f'{action} {i}') for i in range(1, 11)]
        groups.append((digits, (prefix + '1..9, 0', action + ' · 0 = 10')))
        groups.append((digits[:9], (prefix + '1..9', action)))
    for prefix, action, directions in [
        ('Win + ', 'Focus window', 'left right'),
        ('Alt + ', 'Move pointer', 'left right up down'),
        ('Win + V + ', 'Move window', 'left right'),
        ('Win + Shift + ', 'Resize the active tile towards the', 'left right'),
    ]:
        members = [(prefix + d.title(), action + ' ' + d) for d in directions.split()]
        arrows = '← → ↑ ↓' if len(members) == 4 else '← →'
        groups.append((members, (prefix + arrows, 'Resize active window' if action.startswith('Resize') else action)))
    groups.extend([
        ([(k, ACTIONS[k]) for k in ('Win + Scroll up', 'Win + Scroll down')],
         ('Win + Scroll ↑ ↓', 'Previous or next occupied workspace')),
        ([MEDIA['XF86AudioLowerVolume'], MEDIA['XF86AudioRaiseVolume']], ('Volume − / +', 'Adjust volume by 5%')),
        ([MEDIA['XF86MonBrightnessDown'], MEDIA['XF86MonBrightnessUp']], ('Brightness − / +', 'Adjust brightness by 5%')),
        ([MEDIA['XF86AudioPrev'], MEDIA['XF86AudioNext']], ('Previous / Next', 'Change track')),
        ([MEDIA['XF86AudioPlay'], MEDIA['XF86AudioPause']], ('Play / Pause', 'Play or pause media')),
    ])
    result = list(items)
    for members, combined in groups:
        if all(item in result for item in members):
            pos = min(result.index(item) for item in members)
            for item in members:
                result.remove(item)
            result.insert(pos, combined)
    return result


def rows():
    result = [explain(b) for b in query('binds')]
    if 'grp:caps_toggle' in query('getoption','input:kb_options').get('str','').split(','):
        result.append(('Caps Lock','Switch keyboard layout'))
    priority = ['Win + P','Win + R','Win + Q','Win + E','Win + F','Win + S','Win + =','Win + O','Win + V']
    return sorted(compact(result),key=lambda r:priority.index(r[0]) if r[0] in priority else len(priority))

if __name__ == '__main__':
    items = rows()
    if '--list' in sys.argv:
        for key,action in items:
            print(key, action, sep='\t')
    else:
        lines = [f'<span foreground="#a5d4ff" weight="bold">{html.escape(key.ljust(21))}</span>  {html.escape(action)}'
                 for key,action in items]
        subprocess.run(['wofi','--dmenu','--conf','/dev/null','--style',str(Path.home()/'.config/wofi/style.css'),
                        '--prompt','Search shortcuts…','--width','760','--height','58%','--location','center',
                        '--insensitive','--allow-markup','--define=parse_search=true','--cache-file','/dev/null'],
                       text=True,input='\n'.join(lines)+'\n',stdout=subprocess.DEVNULL)
