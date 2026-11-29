"""CLI: ``moodletracker [db init|db check|db schema|run|worker|serve|samples|search]``."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated

import typer

from moodletracker.config import Settings, get_settings
from moodletracker.errors import ConfigurationError, MoodleTrackerError
from moodletracker.logs import configure_logging, get_logger

app = typer.Typer(
    no_args_is_help=True, add_completion=False, help="Pipeline Moodle → Second Brain (.md) → RAG (pgvector)."
)
db_app = typer.Typer(no_args_is_help=True, help="Banco de dados.")
app.add_typer(db_app, name="db")
moodle_app = typer.Typer(no_args_is_help=True, help="Conector Moodle (Web Services).")
app.add_typer(moodle_app, name="moodle")
log = get_logger("moodletracker.cli")


def _settings() -> Settings:
    try:
        s = get_settings()
    except Exception as exc:  # pydantic.ValidationError → mensagem legível
        typer.secho(f"Configuração inválida:\n{exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(2) from exc
    configure_logging(s)
    return s


def _fail(exc: Exception) -> None:
    typer.secho(f"Erro: {exc}", fg=typer.colors.RED, err=True)
    raise typer.Exit(1) from exc


@db_app.command("init")
def db_init() -> None:
    """Cria extensão pgvector, tabelas e índice vetorial (idempotente)."""
    from moodletracker.db.engine import make_engine
    from moodletracker.db.schema import check_db, init_db

    s = _settings()
    engine = make_engine(s)
    url = engine.url
    typer.echo(f"Conectando em {url.host}:{url.port}/{url.database} (timeout {s.db_connect_timeout_s}s)…")
    try:
        init_db(engine, s.embedding_dim)
        info = check_db(engine, s.embedding_dim)
    except ConfigurationError as exc:
        _fail(exc)
    finally:
        engine.dispose()
    typer.secho(f"Banco pronto: {info}", fg=typer.colors.GREEN)


@db_app.command("check")
def db_check() -> None:
    """Verifica conexão, pgvector e dimensão dos embeddings."""
    from moodletracker.db.engine import make_engine
    from moodletracker.db.schema import check_db

    s = _settings()
    engine = make_engine(s)
    try:
        typer.echo(check_db(engine, s.embedding_dim))
    except ConfigurationError as exc:
        _fail(exc)
    finally:
        engine.dispose()


@db_app.command("schema")
def db_schema(
    out: Annotated[Path | None, typer.Option(help="Grava em arquivo em vez de stdout")] = None,
    dim: Annotated[int | None, typer.Option(help="Dimensão do vetor (padrão: MT_EMBEDDING_DIM)")] = None,
) -> None:
    """Imprime o DDL de referência gerado a partir dos modelos ORM."""
    from moodletracker.db.schema import render_schema_sql

    sql = render_schema_sql(dim or Settings().embedding_dim)
    if out:
        out.write_text(sql, encoding="utf-8")
        typer.echo(f"Escrito em {out}")
    else:
        sys.stdout.write(sql)


def _moodle_client(s: Settings):  # type: ignore[no-untyped-def]
    from moodletracker.collectors.moodle.factory import build_moodle_client

    if not s.moodle_base_url:
        raise ConfigurationError("Defina MT_MOODLE_BASE_URL (e MT_MOODLE_USERNAME/MT_MOODLE_PASSWORD) no .env")
    return build_moodle_client(s)


@moodle_app.command("check")
def moodle_check(
    contents: Annotated[bool, typer.Option("--contents", help="Também conta os materiais por disciplina")] = False,
) -> None:
    """Testa o login no Moodle e lista suas disciplinas (não baixa nada)."""
    from collections import Counter

    s = _settings()
    client = None
    try:
        client = _moodle_client(s)
        site = client.site_info()
        mode = getattr(client, "mode", s.moodle_mode.value)
        typer.secho(f"✓ Conectado a {site.sitename} como {site.fullname} — modo {mode}", fg=typer.colors.GREEN)
        courses = client.list_courses()
        typer.echo(f"{len(courses)} disciplina(s):")
        for course in courses:
            mark = "" if not s.moodle_course_ids or course.id in s.moodle_course_ids else "  (fora do filtro)"
            line = f"  [{course.id}] {course.fullname}{mark}"
            if contents:
                kinds = Counter(r.module_type for r in client.iter_resources(course))
                line += "  — " + (
                    ", ".join(f"{k}: {v}" for k, v in sorted(kinds.items())) or "nenhum material reconhecido"
                )
            typer.echo(line)
    except MoodleTrackerError as exc:
        _fail(exc)
    finally:
        if client is not None:
            client.close()


@moodle_app.command("grades")
def moodle_grades() -> None:
    """Sincroniza notas, prazos e status de envio (sem baixar materiais) e mostra o resumo."""
    from datetime import UTC, datetime

    from moodletracker.academic.calc import official_standing, standing
    from moodletracker.academic.terms import current_term, term_of
    from moodletracker.collectors.base import build_collector
    from moodletracker.container import build_container

    s = _settings()
    c = build_container(s)
    try:
        c.ensure_schema()
        sync = c.academic_sync(build_collector(s))
        if sync is None:
            raise ConfigurationError("Painel acadêmico requer MT_COLLECTOR_ADAPTER=moodle e MT_ACADEMIC_ENABLED=true")
        stats = sync.sync()
        typer.secho(f"✓ Sincronizado: {stats}", fg=typer.colors.GREEN)
        names = {co.id: co.name for co, _ in c.repo.list_courses()}
        grades, official = c.academic.grades(), c.academic.official_grades()
        current = current_term(list(names.values()))
        n = s.official_periods
        typer.echo(f"\nMédia final = média de P1..P{n} ≥ {s.passing_grade:g} · semestre atual: {current or '?'}")
        for cid in sorted(set(grades) | set(official), key=lambda i: names.get(i, "")):
            name = names.get(cid, str(cid))
            if current and term_of(name) not in (current, None):
                continue
            moodle = standing(grades.get(cid, []), passing=s.passing_grade, scale=s.grade_scale)
            periods = [official.get(cid, {}).get(p) for p in range(1, n + 1)]
            o = official_standing(
                periods,
                passing=s.passing_grade,
                scale=s.grade_scale,
                activities=moodle.partial_average,
                activities_weight=s.activities_weight,
            )
            ps = "  ".join(f"P{i + 1}={v:g}" if v is not None else f"P{i + 1}=—" for i, v in enumerate(periods))
            need = ""
            if o.final is None and o.needed is not None and o.status.value != "aprovado":
                need = f" · precisa {o.needed:g}" + (
                    f" (≈{o.exam_needed_estimate:g} na prova)" if o.exam_needed_estimate else ""
                )
            act = f"{moodle.partial_average:g}" if moodle.partial_average is not None else "—"
            typer.echo(f"  {name}: {o.status.value:<15} {ps}{need} · atividades Moodle {act}")
        now = datetime.now(UTC)
        pending = c.academic.deadlines()
        typer.echo(f"\nPendências: {len(pending)}")
        for d in pending[:15]:
            flag = "ATRASADA " if d.due_at < now else ""
            typer.echo(f"  {flag}{d.due_at.astimezone():%d/%m %H:%M}  {d.course_name or ''} › {d.name}")
    except MoodleTrackerError as exc:
        _fail(exc)
    finally:
        c.close()


@moodle_app.command("debug")
def moodle_debug(course_id: Annotated[int, typer.Argument(help="ID da disciplina (veja `moodle check`)")]) -> None:
    """Salva o HTML da página da disciplina e mostra o que o parser reconheceu (diagnóstico do modo web)."""
    from moodletracker.collectors.moodle.web_client import MoodleWebClient

    s = _settings()
    if not s.moodle_base_url:
        _fail(ConfigurationError("Defina MT_MOODLE_BASE_URL no .env"))
        return
    client = MoodleWebClient(
        base_url=s.moodle_base_url,
        username=s.moodle_username,
        password=s.moodle_password.get_secret_value() if s.moodle_password else None,
        cache_dir=s.moodle_cache_dir,
        timeout_s=s.moodle_timeout_s,
    )
    try:
        client.site_info()
        out = s.moodle_cache_dir / "debug" / f"course-{course_id}.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        html = client.course_html(course_id)
        out.write_text(html, encoding="utf-8")
        from moodletracker.collectors.moodle.protocol import MoodleCourse

        resources = list(client.iter_resources(MoodleCourse(id=course_id, shortname="", fullname=f"curso {course_id}")))
        typer.echo(f"HTML salvo em {out} (contém dados da sua conta — não publique)")
        typer.echo("Estrutura da página (pode compartilhar):")
        for key, value in client.structure_report(html).items():
            typer.echo(f"  {key}: {value}")
        typer.echo(f"{len(resources)} material(is) reconhecido(s):")
        for r in resources:
            typer.echo(f"  [{r.module_type}] {r.section_name} › {r.module_name}  ({r.filename})")
    except MoodleTrackerError as exc:
        _fail(exc)
    finally:
        client.close()


@app.command()
def run() -> None:
    """Executa UMA passada do pipeline (coleta → .md → chunks → embeddings)."""
    from moodletracker.container import build_container
    from moodletracker.domain.models import RunStatus, RunTrigger

    s = _settings()
    c = build_container(s)
    try:
        c.ensure_schema()
        report = c.pipeline().run(RunTrigger.CLI)
    except MoodleTrackerError as exc:
        _fail(exc)
    finally:
        c.close()
    color = typer.colors.GREEN if report.status is RunStatus.SUCCEEDED else typer.colors.RED
    typer.secho(f"Execução #{report.run_id}: {report.status.value} {report.as_stats()}", fg=color)
    if report.error:
        typer.secho(report.error, fg=typer.colors.RED, err=True)
    if report.status is RunStatus.FAILED:
        raise typer.Exit(1)


@app.command()
def worker() -> None:
    """Scheduler standalone (sem HTTP). Use com `serve` + MT_SCHEDULER_ENABLED=false para separar processos."""
    from moodletracker.container import build_container
    from moodletracker.scheduler.worker import ScheduledWorker

    s = _settings()
    c = build_container(s)
    try:
        c.ensure_schema()
    except MoodleTrackerError as exc:
        c.close()
        _fail(exc)
    w = ScheduledWorker(lambda t: c.pipeline().run(t), s.schedule_interval_seconds, blocking=True)
    try:
        w.start()
    except (KeyboardInterrupt, SystemExit):
        log.info("worker.interrupted")
    finally:
        w.shutdown()
        c.close()


@app.command()
def serve(
    host: Annotated[str | None, typer.Option(help="Padrão: MT_API_HOST")] = None,
    port: Annotated[int | None, typer.Option(help="Padrão: MT_API_PORT")] = None,
    scheduler: Annotated[
        bool | None, typer.Option("--scheduler/--no-scheduler", help="Padrão: MT_SCHEDULER_ENABLED")
    ] = None,
) -> None:
    """API + web UI (e scheduler embutido, se habilitado)."""
    import uvicorn

    from moodletracker.api.app import create_app

    s = _settings()
    application = create_app(s, start_scheduler=scheduler)
    uvicorn.run(application, host=host or s.api_host, port=port or s.api_port, log_config=None)


@app.command()
def samples(dest: Annotated[Path | None, typer.Option(help="Padrão: MT_INBOX_DIR")] = None) -> None:
    """Cria materiais de exemplo (PDF, PPTX, HTML) na pasta de entrada."""
    from moodletracker.devtools.samples import create_sample_inbox

    s = _settings()
    for p in create_sample_inbox(dest or s.inbox_dir):
        typer.echo(f"  + {p}")


@app.command()
def search(
    query: str,
    k: Annotated[int, typer.Option("--k", "-k", min=1, max=50, help="Número de trechos")] = 5,
) -> None:
    """Busca semântica nos chunks (requer MT_EMBEDDING_PROVIDER configurado). Mostra as citações."""
    from moodletracker.container import build_container

    s = _settings()
    c = build_container(s)
    try:
        if c.embedder is None:
            raise ConfigurationError("Embeddings desativados (MT_EMBEDDING_PROVIDER=none).")
        vec = c.embedder.embed([query])[0]
        hits = c.repo.search_chunks(vec, k=k)
    except MoodleTrackerError as exc:
        _fail(exc)
    finally:
        c.close()
    if not hits:
        typer.echo("Nenhum trecho indexado com embedding.")
    for h in hits:
        typer.secho(f"[{1 - h.distance:.3f}] {h.document_path} · {h.locator}", fg=typer.colors.CYAN)
        typer.echo(f"   {h.heading_path}")
        typer.echo("   " + h.content[:240].replace("\n", " ") + ("…" if len(h.content) > 240 else ""))


@app.command()
def timeline(
    course: Annotated[str | None, typer.Argument(help="Nome ou sigla da disciplina (ex.: 'banco', 'POO')")] = None,
    n: Annotated[int, typer.Option("--n", "-n", min=1, max=500, help="Itens por disciplina")] = 15,
) -> None:
    """Materiais do mais recente ao mais antigo, com a data estimada de publicação (usada pelo assistente)."""
    from moodletracker.agent.timeline import build_timeline, detect_courses, fold
    from moodletracker.container import build_container

    s = _settings()
    c = build_container(s)
    try:
        courses = [(co.id, co.name) for co, _ in c.repo.list_courses()]
        ids = None
        if course:
            ids = detect_courses(course, courses) or [cid for cid, name in courses if fold(course) in fold(name)]
            if not ids:
                typer.secho(f"Nenhuma disciplina corresponde a '{course}'.", fg=typer.colors.YELLOW)
                raise typer.Exit(1)
        entries = build_timeline(c.repo.timeline_rows(ids))
    except MoodleTrackerError as exc:
        _fail(exc)
    finally:
        c.close()
    current = None
    for e in sorted(entries, key=lambda e: (e.course, e.rank)):
        if e.rank > n:
            continue
        if e.course != current:
            current = e.course
            typer.secho(f"\n{e.course}", bold=True)
        typer.echo(f"  {e.rank:>3}. {e.label():<17} {e.source:<10} {e.title}  ·  {e.module}")
    typer.echo("\n~ = data estimada pela ordem de publicação no Moodle (id do módulo) entre datas conhecidas.")


if __name__ == "__main__":
    app()
