#!/usr/bin/env python3
"""User-approved pilot: exactly 12 new 1-user, 20s measurements, no 108-run batch."""
import json
from pathlib import Path
import sys
import experiment as exp
import netem
cl=exp.cl
c=cl.config(); assert c.get('NETWORK_CHANGE_APPROVED')=='yes'
out=cl.result_dir('pilot-12'); print(out,flush=True)
# Keep AX bootstrapping out of the measurement interval. Existing colocate d0 smoke is retained.
spread=out/'placement-spread';spread.mkdir();exp.deploy(c,'spread',spread)
command=[sys.executable,str(Path(__file__).parent/'experiment.py'),'smoke','--placement','spread']
cl.run(command+['--delay','0'])
for delay in (5,10):
    dest=out/f'spread-d{delay}-netem';dest.mkdir()
    netem.execute(c,delay,command+['--delay',str(delay)],dest)
co=out/'placement-colocate';co.mkdir();exp.deploy(c,'colocate',co)
dest=out/'colocate-d10-netem';dest.mkdir()
netem.execute(c,10,[sys.executable,str(Path(__file__).parent/'experiment.py'),'smoke','--placement','colocate','--delay','10'],dest)
(out/'SUCCESS').write_text('12 new pilot measurements: spread d0/d5/d10 + colocate d10, three behaviours each\n')
