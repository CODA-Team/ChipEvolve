"""The common compiler honors the already requested single LTO worker."""

import shlex
from types import SimpleNamespace

import pytest

from scripts.workspace import build_openroad_variant_relink as build


def test_explicit_core_does_not_need_a_git_checkout_in_the_relink_container(
    tmp_path, monkeypatch
):
    core = tmp_path / "core"
    monkeypatch.setattr(build.sys, "argv", ["relink", "--core-root", str(core)])
    monkeypatch.setattr(build, "maybe_delegate", lambda *_args: None)
    monkeypatch.setattr(
        build,
        "resolve_runtime_paths",
        lambda **_kwargs: SimpleNamespace(
            orfs_root=tmp_path / "orfs", agent_root=tmp_path, state_root=tmp_path
        ),
    )
    monkeypatch.setattr(
        build.subprocess, "check_output", lambda *args, **kwargs: pytest.fail("ran Git")
    )
    with pytest.raises(SystemExit, match="Missing common-core compile_commands"):
        build.main()


@pytest.mark.parametrize("platform", [False, True])
@pytest.mark.parametrize("explicit_single_worker", [False, True])
def test_real_relink_keeps_flags_paths_and_native_mode(
    tmp_path, monkeypatch, platform, explicit_single_worker
):
    monkeypatch.delenv("DPL_EVOLVE_PLATFORM_PROFILE", raising=False)
    if platform:
        monkeypatch.setenv("DPL_EVOLVE_PLATFORM_PROFILE", "selected-platform.json")
    core = tmp_path / "core"
    link = core / "src/CMakeFiles/openroad.dir/link.txt"
    link.parent.mkdir(parents=True)
    flags = ["-O3", "-flto=auto", "-fno-fat-lto-objects"]
    if explicit_single_worker:
        flags.append("-flto=1")
    arguments = [
        "/usr/bin/c++",
        *flags,
        "object with spaces.o",
        "dpl_evolve/dpl_evolve.a",
        "-o",
        "../bin/openroad",
    ]
    link.write_text(shlex.join(arguments) + "\n")
    seen = []
    monkeypatch.setattr(
        build, "run_shell", lambda command, **kw: seen.append((command, kw))
    )
    variant, installation = tmp_path / "variant", tmp_path / "install"
    result = build.relink_openroad(
        core_build=core, variant_build=variant, install_root=installation
    )
    expected = list(arguments)
    if platform and explicit_single_worker:
        expected.remove("-flto=auto")
    expected[expected.index("dpl_evolve/dpl_evolve.a")] = str(
        variant / "src/dpl_evolve/dpl_evolve.a"
    )
    expected[-1] = str(installation / "bin/openroad")
    assert result == installation / "bin/openroad"
    assert len(seen) == 1 and shlex.split(seen[0][0]) == expected
    assert seen[0][1]["cwd"] == core / "src"


def test_variant_archives_only_use_objects_compiled_from_current_sources(
    tmp_path, monkeypatch
):
    core, variant = tmp_path / "core", tmp_path / "variant"
    core_source, variant_source = core / "source", variant / "source"
    core_build, variant_build = core / "build", variant / "build"
    core_dpl_build = core_build / "src/dpl_evolve"
    variant_dpl_build = variant_build / "src/dpl_evolve"
    object_dir = "CMakeFiles/dpl_evolve_lib.dir/src"
    (variant_dpl_build / object_dir).mkdir(parents=True)
    (variant_source / "src").mkdir(parents=True)
    for name in ("current", "added"):
        (variant_source / "src" / f"{name}.cpp").touch()
    for name in ("deleted", "orphan"):
        (variant_dpl_build / object_dir / f"{name}.cpp.o").touch()

    entries = []
    for name in ("current", "deleted"):
        source = core_source / "src" / f"{name}.cpp"
        entries.append(
            {
                "directory": str(core_dpl_build),
                "file": str(source),
                "command": f"c++ -o {object_dir}/{name}.cpp.o -c {source}",
            }
        )
    current = build.add_variant_only_source_compile_entries(
        compile_entries=entries,
        core_dpl_src=core_source,
        variant_dpl_src=variant_source,
    )
    commands = []
    monkeypatch.setattr(
        build, "run_shell", lambda command, **_: commands.append(shlex.split(command))
    )
    compiled = build.compile_variant_objects(
        compile_entries=current,
        core_build=core_build,
        core_dpl_src=core_source,
        variant_build=variant_build,
        variant_dpl_src=variant_source,
        threads=1,
    )
    assert {command[-1] for command in commands} == {
        str(variant_source / "src/current.cpp"),
        str(variant_source / "src/added.cpp"),
    }

    recipe = tmp_path / "link.txt"
    recipe.write_text(
        f"ar qc libdpl_evolve_lib.a {object_dir}/current.cpp.o {object_dir}/deleted.cpp.o\nranlib libdpl_evolve_lib.a\n"
    )
    monkeypatch.setattr(
        build, "resolve_archive_tool", lambda *, tool_kind, **_: tool_kind
    )
    commands.clear()
    build.run_link_recipe(recipe, cwd=variant_dpl_build, compiled_objects=compiled)
    build.append_extra_dpl_lib_objects(
        core_link_txt=recipe,
        variant_dpl_build=variant_dpl_build,
        compiled_objects=compiled,
    )
    assert [arg for command in commands for arg in command if arg.endswith(".o")] == [
        f"{object_dir}/current.cpp.o",
        f"{object_dir}/added.cpp.o",
    ]
