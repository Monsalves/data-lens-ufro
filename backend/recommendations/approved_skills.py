"""Load the immutable c2bd98a bundle as pathless Strands objects, once per run."""
from hashlib import sha256
import json
from pathlib import Path

from strands.vended_plugins.skills import AgentSkills, Skill

from backend.recommendations.inference import OperationError

ROOT = Path(__file__).resolve().parents[2] / "docs" / "skills-candidatas"
BUNDLE_VERSION = "c2bd98ad49a29ae3adb93ddb23907fdd4a8b161d"
MANIFEST_SHA256 = "78ef2314262204215e876af4145b2d18dd414210034543ce7c91787032817080"


def approved_plugin(sdk_version):
    try:
        manifest = ROOT / "manifiesto.json"
        if manifest.resolve() != manifest or not manifest.is_file() or manifest.stat().st_size > 16384:
            raise ValueError
        raw = manifest.read_bytes()
        if sha256(raw).hexdigest() != MANIFEST_SHA256:
            raise ValueError
        data = json.loads(raw)
        if data["sdk"] != f"strands-agents=={sdk_version}" or len(data["archivos"]) != 7:
            raise ValueError
        skills = []
        for entry in data["archivos"]:
            path = ROOT / "skills" / entry["name"] / "SKILL.md"
            if (path != ROOT / entry["archivo"] or path.resolve() != path or not path.is_file()
                    or path.stat().st_size != entry["bytes"]):
                raise ValueError
            raw = path.read_bytes()
            if sha256(raw).hexdigest() != entry["sha256"]:
                raise ValueError
            skill = Skill.from_content(raw.decode("utf-8"), strict=True)
            if (skill.name != entry["name"] or skill.path is not None
                    or len(skill.instructions.encode()) != entry["activacion_bytes"]):
                raise ValueError
            skills.append(skill)
        plugin = AgentSkills(skills=skills, strict=True)
        if len(plugin.get_available_skills()) != 7 or [t.tool_name for t in plugin.tools] != ["skills"]:
            raise ValueError
        return plugin
    except (OSError, ValueError, RuntimeError):
        raise OperationError("SkillIntegrityError", "No se pudo verificar el conjunto de skills aprobado.", 500) from None
