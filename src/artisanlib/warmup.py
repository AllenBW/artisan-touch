#
# ABOUT
# The time between START and CHARGE is the drum warming up, not the roast. A roast's times are counted from CHARGE
# (every mark, the development, the plan's targets), so a long wait never lengthened a roast; but all of it was
# written into the roast's file, a reading every two seconds for as long as the roaster stood there recording.
#
# What is kept of it: the last WARMUP_KEEP_S seconds before CHARGE (the drum and exhaust temperatures the beans went
# into, which explain a roast: one charged 9 C low ran 30 s slower to DRY END), and one line in the roast's notes that
# says how long the warm-up was and what the temperatures were at CHARGE. The readings before that are left out of
# the file. What happened in them (the elements switched on at the start) is kept, at the first reading of the file.
#
# This is done to the profile as it is written (ApplicationWindow.getProfile), not to the roast in memory: nothing is
# taken from a roast that is still being recorded. A profile with no CHARGE, or with less warm-up than is kept, is
# left as it is.

# LICENSE
# This program or module is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

from typing import Final, Any

WARMUP_KEEP_S: Final[float] = 120.0 # of the time before CHARGE, this much is kept in the roast's file
NOTE_TAG: Final[str] = '[warm-up]'
SAMPLED: Final[tuple[str, ...]] = ('timex', 'temp1', 'temp2') # a value a reading
SAMPLED_NESTED: Final[tuple[str, ...]] = ('extratimex', 'extratemp1', 'extratemp2') # per extra device, a value a reading


def mmss(seconds:float) -> str:
    whole = int(round(seconds))
    return f'{whole // 3600}:{whole % 3600 // 60:02d}:{whole % 60:02d}' if whole >= 3600 else f'{whole // 60}:{whole % 60:02d}'


def cut_index(timex:list[float], charge:int, keep_s:float = WARMUP_KEEP_S) -> int:
    """The number of readings to leave out at the start: those more than keep_s before CHARGE. 0 if there are none."""
    if not 0 < charge < len(timex):
        return 0
    first = timex[charge] - keep_s
    n = 0
    while n < charge and timex[n] < first:
        n += 1
    return n


def note(warmup_s:float, kept_s:float, et:float|None, bt:float|None) -> str:
    """'[warm-up] 58:10 before CHARGE, not roast time (the last 2:00 are kept) · at CHARGE: ET 195, BT 246'"""
    at = ', '.join(f'{name} {value:.0f}' for name, value in (('ET', et), ('BT', bt)) if value is not None and value != -1)
    return f'{NOTE_TAG} {mmss(warmup_s)} before CHARGE, not roast time (the last {mmss(kept_s)} are kept)' + (f' · at CHARGE: {at}' if at else '')


def trim(profile:dict[str, Any], keep_s:float = WARMUP_KEEP_S) -> int:
    """Leaves the readings more than keep_s before CHARGE out of a profile about to be written, and says so in its
    notes. Returns how many readings were left out (0: the profile is as it was). The lists of the profile are
    replaced, never changed: they are the roast's own lists."""
    timex = profile.get('timex')
    timeindex = profile.get('timeindex')
    if not isinstance(timex, list) or not isinstance(timeindex, list) or len(timeindex) < 1:
        return 0
    charge = timeindex[0]
    if not isinstance(charge, int):
        return 0
    n = cut_index(timex, charge, keep_s)
    if n <= 0:
        return 0
    samples = len(timex)
    # every list that has a value a reading must be cut alike: a profile where one is not is left alone
    for key in SAMPLED:
        if not isinstance(profile.get(key), list) or len(profile[key]) != samples:
            return 0
    for key in SAMPLED_NESTED:
        if key in profile and not (isinstance(profile[key], list) and all(isinstance(x, list) and len(x) == samples for x in profile[key])):
            return 0
    warmup_s = timex[charge] - timex[0]
    kept_s = timex[charge] - timex[n]
    et = profile['temp1'][charge]
    bt = profile['temp2'][charge]
    for key in SAMPLED:
        profile[key] = profile[key][n:]
    for key in SAMPLED_NESTED:
        if key in profile:
            profile[key] = [x[n:] for x in profile[key]]
    # the marks are indexes of readings: CHARGE first (-1: none), the others 0 while not made
    profile['timeindex'] = [charge - n] + [(i - n if isinstance(i, int) and i > 0 else i) for i in timeindex[1:]]
    # so are the events: one from before what is kept (the elements at the start) is kept, at the first reading
    events = profile.get('specialevents')
    if isinstance(events, list):
        profile['specialevents'] = [max(0, i - n) if isinstance(i, int) else i for i in events]
    notes = str(profile.get('roastingnotes') or '')
    if NOTE_TAG not in notes:
        line = note(warmup_s, kept_s, et, bt)
        profile['roastingnotes'] = f'{notes}\n{line}' if notes.strip() else line
    return n
