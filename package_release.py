"""Release credential-free source package and a separate verified sample workbook ZIP."""
import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT=Path(__file__).resolve().parent
p=argparse.ArgumentParser()
p.add_argument('destination',type=Path)
p.add_argument('--sample-folder',type=Path)
args=p.parse_args()
args.destination.mkdir(parents=True,exist_ok=True)


def archive(dest, files):
    with ZipFile(dest,'w',ZIP_DEFLATED) as out:
        for source,name in files:
            out.write(source,name)
    with ZipFile(dest) as out:
        assert out.testzip() is None and set(out.namelist())=={n for _,n in files}
    print(f'{dest}: {len(files)} files')


exporter=ROOT/'exporter'
files=[ROOT/name for name in ('README.md','Forever-consumables.md','app.py','Start Raid Studio.pyw',
                              'build_app.py','build.bat','RaidStudio.spec','requirements-build.txt','package_release.py')]
files += sorted(exporter.glob('*.py'))+sorted(exporter.glob('*.json'))+[exporter/'requirements.txt']
files += sorted((exporter/'data').glob('*.json'))+[exporter/'data'/'WoWSims-LICENSE.txt']
files += sorted((ROOT/'tests').glob('*.py'))
archive(args.destination/'WoWForever_Raid_Studio.zip',[(f,'WoW Forever Raid Studio/'+f.relative_to(ROOT).as_posix()) for f in files])
if args.sample_folder:
    folder=args.sample_folder
    workbooks=sorted(folder.glob('*_Merged_*_Z2981.xlsx'))
    assert len(workbooks)==2 and {f.name.split('_')[0] for f in workbooks}=={'RPB','CLA'}
    archive(args.destination/'Hyjal_Two_Team_CLA_RPB_Example.zip',[(f,f.name) for f in workbooks])
