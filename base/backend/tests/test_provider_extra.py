"""The identity provider's libraries are the `provider` extra (uniops-base[provider]): a module that only signs in
through the provider installs neither authlib, joserfc nor bcrypt. Each check runs in a fresh interpreter in which
those three cannot be imported (a finder refuses them, as if they were not installed), so nothing this suite already
imported hides a dependency."""
import subprocess
import sys
import textwrap
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROVIDER_LIBS = ("authlib", "bcrypt", "joserfc")

# A finder that makes the provider's libraries look uninstalled. The code under test runs after it.
WITHOUT = textwrap.dedent(f"""
    import sys
    from importlib.abc import MetaPathFinder
    BLOCKED = {PROVIDER_LIBS!r}
    class NotInstalled(MetaPathFinder):
        def find_spec(self, name, path=None, target=None):
            if name.split(".")[0] in BLOCKED:
                raise ModuleNotFoundError(f"No module named {{name!r}}", name=name)
            return None
    sys.meta_path.insert(0, NotInstalled())
""")


def run(code: str, *, without: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-c", (WITHOUT if without else "") + textwrap.dedent(code)],
                          cwd=ROOT, capture_output=True, text=True, timeout=120)


def test_a_module_that_only_signs_in_needs_none_of_the_provider_libraries():
    r = run("""
        import uniops_base, uniops_base.app, uniops_base.services, uniops_base.repository
        import uniops_base.identity, uniops_base.identity.oidc, uniops_base.identity.sign_in
        from uniops_base.identity import IdentityDirectory, impersonation_resolver
        loaded = sorted({m.split(".")[0] for m in sys.modules} & set(BLOCKED))
        print("loaded:", loaded)
    """)
    assert r.returncode == 0, r.stderr
    assert "loaded: []" in r.stdout


def test_without_the_extra_the_provider_says_what_to_install():
    r = run("""
        try:
            import uniops_base.identity.provider
        except ImportError as e:
            print(type(e).__name__, "|", e)
        else:
            print("imported")
    """)
    assert r.returncode == 0, r.stderr
    # an ImportError in words, not the bare ModuleNotFoundError of the first library it lacks
    assert r.stdout.startswith("ImportError | the identity provider needs "), r.stdout
    assert "install uniops-base[provider]" in r.stdout
    # deny on any of its parts: a submodule runs the package's check first
    r = run("""
        try:
            from uniops_base.identity.provider.sign_in_code import SignInCodeService
        except ImportError as e:
            print(type(e).__name__, "|", e)
    """)
    assert r.stdout.startswith("ImportError | ") and "uniops-base[provider]" in r.stdout, r.stdout


def test_with_the_extra_the_provider_imports():
    r = run("import uniops_base.identity.provider as p; print(p.IdentityProvider.__name__)", without=False)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "IdentityProvider"


def test_the_extra_is_declared_once_and_the_base_pins_do_not_list_it():
    names = lambda f: {l.split("==")[0].strip().lower() for l in (ROOT / f).read_text().splitlines()  # noqa: E731
                       if l.strip() and not l.lstrip().startswith(("#", "-r"))}
    assert names("requirements-provider.txt") == set(PROVIDER_LIBS)
    assert not names("requirements.txt") & set(PROVIDER_LIBS)
    dev = (ROOT / "requirements-dev.txt").read_text().splitlines()
    assert "-r requirements.txt" in dev and "-r requirements-provider.txt" in dev   # the base's tests test the provider
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert set(project["project"]["dynamic"]) == {"dependencies", "optional-dependencies"}
    dynamic = project["tool"]["setuptools"]["dynamic"]
    assert dynamic["dependencies"] == {"file": ["requirements.txt"]}
    assert dynamic["optional-dependencies"] == {"provider": {"file": ["requirements-provider.txt"]}}
