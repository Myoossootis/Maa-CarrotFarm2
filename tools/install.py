from pathlib import Path

import shutil
import sys

try:
    import jsonc
except ModuleNotFoundError as e:
    raise ImportError(
        "Missing dependency 'json-with-comments' (imported as 'jsonc').\n"
        f"Install it with:\n  {sys.executable} -m pip install json-with-comments\n"
        "Or add it to your project's requirements."
    ) from e

if __package__:
    from .configure import configure_ocr_model
else:
    from configure import configure_ocr_model


working_dir = Path(__file__).parent.parent.resolve()
install_path = working_dir / Path("install")


def get_dotnet_platform_tag():
    """自动检测当前平台并返回对应的dotnet平台标签"""
    if os_name == "win" and arch == "x86_64":
        platform_tag = "win-x64"
    elif os_name == "win" and arch == "aarch64":
        platform_tag = "win-arm64"
    elif os_name == "macos" and arch == "x86_64":
        platform_tag = "osx-x64"
    elif os_name == "macos" and arch == "aarch64":
        platform_tag = "osx-arm64"
    elif os_name == "linux" and arch == "x86_64":
        platform_tag = "linux-x64"
    elif os_name == "linux" and arch == "aarch64":
        platform_tag = "linux-arm64"
    else:
        print("Unsupported OS or architecture.")
        print("available parameters:")
        print("version: e.g., v1.0.0")
        print("os: [win, macos, linux, android]")
        print("arch: [aarch64, x86_64]")
        sys.exit(1)

    return platform_tag


def install_deps():
    if not (working_dir / "deps" / "bin").exists():
        print('Please download the MaaFramework to "deps" first.')
        print('请先下载 MaaFramework 到 "deps"。')
        sys.exit(1)

    if os_name == "android":
        shutil.copytree(
            working_dir / "deps" / "bin",
            install_path,
            dirs_exist_ok=True,
        )
        shutil.copytree(
            working_dir / "deps" / "share" / "MaaAgentBinary",
            install_path / "MaaAgentBinary",
            dirs_exist_ok=True,
        )
    else:
        shutil.copytree(
            working_dir / "deps" / "bin",
            install_path / "runtimes" / get_dotnet_platform_tag() / "native",
            ignore=shutil.ignore_patterns(
                "*MaaDbgControlUnit*",
                "*MaaThriftControlUnit*",
                "*MaaRpc*",
                "*MaaHttp*",
                "plugins",
                "*.node",
                "*MaaPiCli*",
            ),
            dirs_exist_ok=True,
        )
        shutil.copytree(
            working_dir / "deps" / "share" / "MaaAgentBinary",
            install_path / "libs" / "MaaAgentBinary",
            dirs_exist_ok=True,
        )
        shutil.copytree(
            working_dir / "deps" / "bin" / "plugins",
            install_path / "plugins" / get_dotnet_platform_tag(),
            dirs_exist_ok=True,
        )



def install_resource():

    configure_ocr_model()

    shutil.copytree(
        working_dir / "assets" / "resource",
        install_path / "assets" / "resource",
        dirs_exist_ok=True,
    )
    shutil.copy2(
        working_dir / "assets" / "interface.json",
        install_path,
    )

    with open(install_path / "interface.json", "r", encoding="utf-8") as f:
        interface = jsonc.load(f)

    interface["version"] = version
    interface["resource"][0]["path"] = ["./assets/resource"]
    interface["agent"]["child_args"] = ["-u", "./agent/main.py"]
    interface["task"] = [task for task in interface["task"]
                         if task["entry"] in {"RuntimePreflight", "RunShortCycle", "RecognizeClockStart", "RefreshOrder", "RunFeedProduction"}]

    with open(install_path / "interface.json", "w", encoding="utf-8") as f:
        jsonc.dump(interface, f, ensure_ascii=False, indent=4)


def install_chores():
    shutil.copy2(
        working_dir / "README.md",
        install_path,
    )
    shutil.copy2(
        working_dir / "LICENSE",
        install_path,
    )


def install_agent():
    # Both packages are flat. Never recursively ship a local experiment,
    # decoded account data or cache folders from a development tree.
    for name in ('agent', 'tools'):
        target = install_path / name
        target.mkdir(parents=True, exist_ok=True)
        for source in (working_dir / name).iterdir():
            if not source.is_file() or source.is_symlink() or source.name.startswith(('cocos_', '_pkg')):
                continue
            if (source.suffix in ('.py', '.ps1') or source.name in
                    ('requirements.txt', 'read_only_game_state.cjs', 'read_only_production.cjs')):
                shutil.copy2(source, target / source.name)
    for relative in ("employee_capabilities.json", "backpack_crops/registry.json", "feed_mutations.json",
                     "decoded_products.json", "manual_planting_geometry.json", "manual_planting_ui.json"):
        destination = install_path / "assets" / "catalog" / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(working_dir / "assets" / "catalog" / relative, destination)


def install_desktop():
    # The root interface belongs to the trimmed Maa launcher. The independent
    # workbench validates its complete template catalog under assets/ instead.
    files = ['assets/interface.json', 'assets/carrot_farm.ico', '启动萝卜家园自动化.cmd',
             '启动萝卜家园自动化.ps1', 'docs/FOREGROUND_SAFE_INPUT.md', 'CHANGELOG.md']
    files += ['app/' + name for name in ('index.html', 'main.cjs', 'preload.cjs', 'ui.js',
                                         'style.css', 'seal.svg', 'valley.svg')]
    for relative in files:
        target = install_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(working_dir / relative, target)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit("Usage: python install.py <version> <os> <arch>")
    version, os_name, arch = sys.argv[1:]
    install_deps()
    install_resource()
    install_chores()
    install_agent()
    if (os_name, arch) == ('win', 'x86_64'):
        install_desktop()

    print(f"Install to {install_path} successfully.")
