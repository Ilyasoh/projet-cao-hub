"""Classe les 141 repos du catalogue par type lançable (runnable_kind).

Usage: py tools/classify_repos.py
Met à jour master.db (repos.runnable_kind) et repos_master.csv. Idempotent.
"""
import csv
import sqlite3
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
DB_PATH = ROOT / "master.db"
CSV_PATH = ROOT / "repos_master.csv"

KINDS = {"gui", "web", "cli", "mcp", "lib", "plugin", "data", "resource"}

MAPPING = {
    # A - CAO 3D et noyaux
    "FreeCAD/FreeCAD": "gui",
    "pascalorg/editor": "web",
    "tangency-labs/solidcraft": "gui",
    "wrong-nebula/sculta": "cli",
    "storytold/cadcraft": "gui",
    "xiangechen/chili3d": "web",
    "HakanSeven12/OpenCADStudio": "gui",
    "solvespace/solvespace": "gui",
    "Open-Cascade-SAS/OCCT": "lib",
    "leozide/leocad": "gui",
    "hannobraun/fornjot": "lib",
    "mkeeter/antimony": "gui",
    "dune3d/dune3d": "gui",
    "ricosjp/truck": "lib",
    "CADmium-Co/CADmium": "web",
    "realthunder/FreeCAD_assembly3": "plugin",
    "Fluid-CAD/FluidCAD": "web",
    "RareSense/Nova3D": "web",
    "mitcad/Mitcad": "gui",
    "OpenGeometry-io/OpenGeometry": "lib",
    "openscad/openscad-playground": "web",
    "marialarsson/tsugite": "gui",
    "BOMWiki/partmode": "web",
    "forgent3d/forgent3d-desktop": "gui",
    # B - CAO Python/scriptee
    "openscad/openscad": "gui",
    "CadQuery/cadquery": "lib",
    "gumyr/build123d": "lib",
    "BelfrySCAD/BOSL2": "data",
    "tpaviot/pythonocc-core": "lib",
    "nophead/NopSCADlib": "data",
    "Haskell-Things/ImplicitCAD": "cli",
    "CadQuery/CQ-editor": "gui",
    "SolidCode/SolidPython": "lib",
    "ostat/gridfinity_extended_openscad": "data",
    "JustinSDK/dotSCAD": "data",
    "orbingol/NURBS-Python": "lib",
    "revarbat/BOSL": "data",
    "Irev-Dev/Round-Anything": "data",
    "ervanalb/keygen": "data",
    "reclosedev/pyautocad": "lib",
    "Kai-Jungsthoefel/SOMA": "gui",
    "partcad/partcad": "cli",
    "dppdppd/The-Boardgame-Insert-Toolkit": "data",
    "bernhard-42/jupyter-cadquery": "plugin",
    # C - CAO 2D/DAO
    "LibreCAD/LibreCAD": "gui",
    "qcad/qcad": "gui",
    "luanshixia/AutoCADCodePack": "lib",
    # D - IA Text-to-CAD/MCP
    "earthtojake/text-to-cad": "web",
    "amagine-ai/Amagine3D": "web",
    "Adam-CAD/CADAM": "web",
    "mixelpixx/KiCAD-MCP-Server": "mcp",
    "neka-nat/freecad-mcp": "mcp",
    "wzyn20051216/solidworks-automation-skill": "mcp",
    "jherrodthomas/automotive-skills-suite": "plugin",
    "Sandflow-ai/sand3d": "web",
    "Pan-Chera/Multi-Agent-CAD": "lib",
    "flowful-ai/cad-skill": "plugin",
    "daobataotie/CAD-MCP": "mcp",
    "puran-water/autocad-mcp": "mcp",
    "Shpigford/nurb": "web",
    "ghbalf/freecad-ai": "plugin",
    "eyfel/mcp-server-solidworks": "mcp",
    "U-C4N/Autocad-MCP": "mcp",
    "SadilKhan/Text2CAD": "resource",
    "Haruhi764/OmniCAD-Skill": "plugin",
    "neka-nat/cad3dify": "lib",
    "FreedomIntelligence/BlenderLLM": "resource",
    "KittyCAD/text-to-cad-ui": "web",
    "BaratiLab/mechanical-engineering-skills": "plugin",
    "Text-to-CadQuery/Text-to-CadQuery": "resource",
    "armpro24-blip/cad-cae-copilot": "mcp",
    "EESJGong/Graph-CAD": "resource",
    # E - ECAD/Electronique
    "atopile/atopile": "cli",
    "KiCad/kicad-source-mirror": "gui",
    "tscircuit/tscircuit": "lib",
    "LibrePCB/LibrePCB": "gui",
    "Digi-Key/digikey-kicad-library": "data",
    "gdsfactory/gdsfactory": "lib",
    "easyw/kicadStepUpMod": "plugin",
    "hildogjr/KiCost": "cli",
    "50an6xy06r6n/hotswap_pcb_generator": "data",
    "Chrismettal/EleLab_v2": "data",
    "heitzmann/gdspy": "lib",
    # F - Automobile/CAN/ECU
    "commaai/opendbc": "lib",
    "linux-can/can-utils": "cli",
    "hypery11/flipper-tesla-fsd": "resource",
    "COVESA/vsomeip": "lib",
    "f-io/LIVI": "gui",
    "rusefi/rusefi": "resource",
    "GENIVI/CANdevStudio": "gui",
    "MatthewKuKanich/CAN_Commander": "gui",
    "autoas/as-deprecated": "lib",
    "cauliflowermossgrape/idrive7-apps": "data",
    "pylessard/python-udsoncan": "lib",
    "Ircama/ELM327-emulator": "cli",
    "provrb/obdium": "gui",
    "linklayer/pyvit": "lib",
    # G - Robotique/Meca/Impression 3D
    "Keychron/Keychron-Keyboards-Hardware-Design": "data",
    "nortikin/sverchok": "plugin",
    "Nate711/StanfordDoggoProject": "data",
    "kennetek/gridfinity-rebuilt-openscad": "data",
    "fanhao375/microduck-replica": "data",
    "AngelLM/Thor": "data",
    "jazwa/rackstack": "data",
    "riskable/void_switch": "data",
    "jaheyns/CfdOF": "plugin",
    "ros/solidworks_urdf_exporter": "plugin",
    "egtwobits/mesh_mesh_align_plus": "plugin",
    "Rhoban/onshape-to-robot": "cli",
    "AFangTeam/PrintLab": "plugin",
    "Neumi/ethersweep": "data",
    "kellerlabs/homeracker": "data",
    "vvhg1/clp-keycaps": "data",
    "riskable/keycap_playground": "data",
    "Stu142/FreeCAD-Gridfinity-Workbench": "plugin",
    "revarbat/snappy-reprap": "data",
    # H - Listes/Ressources
    "jaredthecoder/awesome-vehicle-security": "resource",
    "Ly0n/awesome-robotic-tooling": "resource",
    "iDoka/awesome-canbus": "resource",
    "ad-si/awesome-3d-printing": "resource",
    "FreeCAD/FreeCAD-library": "data",
    "m2n037/awesome-mecheng": "resource",
    "Marcin214/awesome-automotive": "resource",
    "FreeCAD/FreeCAD-addons": "resource",
    "iDoka/awesome-automotive-can-id": "resource",
    "worldbench/awesome-vla-for-ad": "resource",
    "mahran-sayed/awesome-aerospace-engineering": "resource",
    "earthtojake/step.parts": "data",
    "mlightcad/awesome-cad": "resource",
    # I - Visionneuses/Conversion
    "flyfish-dev/file-viewer": "lib",
    "mlt131220/Astral3D": "lib",
    "fougue/mayo": "gui",
    "donalffons/opencascade.js": "lib",
    "datadrivenconstruction/cad2data-Revit-IFC-DWG": "cli",
    # J - Autres/Hors sujet
    "Dujltqzv/Some-Many-Books": "resource",
    "HeyPuter/everything": "web",
    "scottbez1/splitflap": "data",
    "home-assistant/android": "resource",
    "autonomous-ai/Personal-AI-Computer": "resource",
    "OpenSparX/MasterAgent": "lib",
    "cryinkfly/SOLIDWORKS-for-Linux": "resource",
}


def apply(db_path=DB_PATH, csv_path=CSV_PATH):
    invalid = set(MAPPING.values()) - KINDS
    if invalid:
        raise ValueError(f"Types inconnus dans MAPPING: {sorted(invalid)}")

    con = sqlite3.connect(db_path)
    try:
        cols = [r[1] for r in con.execute("PRAGMA table_info(repos)")]
        if "runnable_kind" not in cols:
            con.execute("ALTER TABLE repos ADD COLUMN runnable_kind TEXT")
        names = {r[0] for r in con.execute("SELECT full_name FROM repos")}
        if names != set(MAPPING):
            raise ValueError(
                f"Mapping incoherent: sans type={sorted(names - set(MAPPING))} "
                f"inconnus={sorted(set(MAPPING) - names)}"
            )
        con.executemany(
            "UPDATE repos SET runnable_kind=? WHERE full_name=?",
            [(kind, name) for name, kind in MAPPING.items()],
        )
        con.commit()
    finally:
        con.close()

    with csv_path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fields = list(reader.fieldnames or [])
        rows = list(reader)
    if "runnable_kind" not in fields:
        fields.append("runnable_kind")
    for row in rows:
        row["runnable_kind"] = MAPPING[row["full_name"]]
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)

    return Counter(MAPPING.values())


if __name__ == "__main__":
    counts = apply()
    for kind in sorted(counts):
        print(f"{kind:<9} {counts[kind]:>3}")
    print(f"{'total':<9} {sum(counts.values()):>3}")
