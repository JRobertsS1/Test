"""CLI interface for PDAB Hearing Scraper."""

import logging
import sys
from pathlib import Path

import click
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.markdown import Markdown

from pdab_scraper.database import HearingDatabase
from pdab_scraper.agent import PDABAgent

console = Console()


def setup_logging(verbose: bool):
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


@click.group()
@click.option("--db", type=click.Path(), default=None, help="Path to database file")
@click.option("-v", "--verbose", is_flag=True, help="Verbose logging")
@click.pass_context
def main(ctx, db, verbose):
    """PDAB Hearing Scraper - Scrape, search, and summarize PDAB hearings across US states."""
    setup_logging(verbose)
    ctx.ensure_object(dict)
    ctx.obj["db_path"] = Path(db) if db else None


@main.command()
@click.option("--state", type=click.Choice(["MD", "CO", "OR", "all"], case_sensitive=False), default="all")
@click.option("--summarize", is_flag=True, help="Auto-summarize hearings with Claude API")
@click.pass_context
def scrape(ctx, state, summarize):
    """Scrape PDAB hearings from state websites."""
    db = HearingDatabase(ctx.obj["db_path"])
    agent = PDABAgent(db=db, auto_summarize=summarize)

    with console.status("[bold green]Scraping PDAB hearings..."):
        if state == "all":
            stats = agent.scrape_all()
            console.print(f"\n[bold green]Scraping complete!")
            console.print(f"  Total found: {stats['total_found']}")
            console.print(f"  New/updated: {stats['new']}")
            if stats["errors"]:
                console.print(f"  [red]Errors: {len(stats['errors'])}")
                for err in stats["errors"]:
                    console.print(f"    - {err}")
        else:
            stats = agent.scrape_state(state.upper())
            console.print(f"\n[bold green]{state.upper()} scraping complete!")
            console.print(f"  Found: {stats['found']}, New: {stats['new']}")

    # Show current stats
    db_stats = db.get_stats()
    console.print(f"\n[bold]Database stats:")
    console.print(f"  Total hearings: {db_stats['total_hearings']}")
    console.print(f"  Total documents: {db_stats['total_documents']}")
    for state_code, count in db_stats.get("by_state", {}).items():
        console.print(f"  {state_code}: {count} hearings")
    db.close()


@main.command()
@click.argument("query")
@click.option("--state", type=click.Choice(["MD", "CO", "OR"], case_sensitive=False), default=None)
@click.option("--limit", default=20, help="Max results")
@click.option("--summarize", is_flag=True, help="Summarize results with Claude API")
@click.pass_context
def search(ctx, query, state, limit, summarize):
    """Full-text search across all hearing records."""
    db = HearingDatabase(ctx.obj["db_path"])

    results = db.search(query, state=state, limit=limit)

    if not results:
        console.print(f"[yellow]No results found for '{query}'")
        db.close()
        return

    console.print(f"\n[bold]Found {len(results)} results for '{query}':\n")

    table = Table(show_header=True, header_style="bold cyan")
    table.add_column("ID", width=4)
    table.add_column("State", width=5)
    table.add_column("Date", width=12)
    table.add_column("Title", width=50)
    table.add_column("Drugs", width=25)

    for h in results:
        table.add_row(
            str(h.get("id", "")),
            h.get("state", ""),
            h.get("date", ""),
            (h.get("title", ""))[:50],
            (h.get("drugs_discussed", "") or "")[:25],
        )

    console.print(table)

    if summarize:
        from pdab_scraper.summarizer import summarize_search_results
        with console.status("[bold green]Generating AI summary..."):
            summary = summarize_search_results(results, query)
        console.print(Panel(Markdown(summary), title="AI Summary", border_style="green"))

    db.close()


@main.command()
@click.option("--state", type=click.Choice(["MD", "CO", "OR"], case_sensitive=False), default=None)
@click.option("--year", type=int, default=None, help="Filter by year")
@click.option("--drug", type=str, default=None, help="Filter by drug name")
@click.option("--limit", default=30, help="Max results")
@click.pass_context
def list_hearings(ctx, state, year, drug, limit):
    """List hearings with optional filters."""
    db = HearingDatabase(ctx.obj["db_path"])
    hearings = db.get_hearings(state=state, year=year, drug=drug, limit=limit)

    if not hearings:
        console.print("[yellow]No hearings found matching filters")
        db.close()
        return

    table = Table(show_header=True, header_style="bold cyan", title="PDAB Hearings")
    table.add_column("ID", width=4)
    table.add_column("State", width=5)
    table.add_column("Date", width=12)
    table.add_column("Type", width=15)
    table.add_column("Status", width=10)
    table.add_column("Title", width=45)
    table.add_column("Drugs", width=20)

    for h in hearings:
        status_style = {
            "completed": "green",
            "scheduled": "yellow",
            "canceled": "red",
        }.get(h.get("status", ""), "white")

        table.add_row(
            str(h.get("id", "")),
            h.get("state", ""),
            h.get("date", ""),
            h.get("hearing_type", ""),
            f"[{status_style}]{h.get('status', '')}",
            (h.get("title", ""))[:45],
            (h.get("drugs_discussed", "") or "")[:20],
        )

    console.print(table)
    db.close()


@main.command()
@click.argument("hearing_id", type=int)
@click.option("--summarize", is_flag=True, help="Generate AI summary")
@click.pass_context
def show(ctx, hearing_id, summarize):
    """Show detailed information for a specific hearing."""
    db = HearingDatabase(ctx.obj["db_path"])
    hearing = db.get_hearing(hearing_id)

    if not hearing:
        console.print(f"[red]Hearing {hearing_id} not found")
        db.close()
        return

    console.print(Panel(
        f"[bold]{hearing['title']}[/bold]\n\n"
        f"State: {hearing['state']}\n"
        f"Date: {hearing['date']}\n"
        f"Type: {hearing.get('hearing_type', 'N/A')}\n"
        f"Status: {hearing.get('status', 'N/A')}\n"
        f"URL: {hearing.get('url', 'N/A')}\n"
        f"Drugs: {hearing.get('drugs_discussed', 'N/A')}",
        title=f"Hearing #{hearing_id}",
        border_style="cyan",
    ))

    # Show document links
    docs = db.get_documents(hearing_id)
    if docs:
        console.print("\n[bold]Documents:")
        for doc in docs:
            console.print(f"  [{doc['doc_type']}] {doc.get('title', '')} - {doc['url']}")

    # Show existing summary
    if hearing.get("summary"):
        console.print(Panel(hearing["summary"], title="Summary", border_style="green"))

    if hearing.get("key_decisions"):
        console.print(Panel(hearing["key_decisions"], title="Key Decisions", border_style="yellow"))

    if hearing.get("public_comments_summary"):
        console.print(Panel(hearing["public_comments_summary"], title="Public Comments", border_style="blue"))

    # Generate new summary if requested
    if summarize and not hearing.get("summary"):
        from pdab_scraper.summarizer import summarize_hearing as do_summarize
        with console.status("[bold green]Generating AI summary..."):
            result = do_summarize(hearing, docs)
        console.print(Panel(result["summary"], title="AI Summary", border_style="green"))
        if result.get("key_decisions"):
            console.print(Panel(result["key_decisions"], title="Key Decisions", border_style="yellow"))

        # Store the summary
        db.conn.execute(
            """UPDATE hearings SET summary = ?, drugs_discussed = COALESCE(?, drugs_discussed),
               key_decisions = ?, public_comments_summary = ?, updated_at = datetime('now')
               WHERE id = ?""",
            (result["summary"], result["drugs_discussed"],
             result["key_decisions"], result["public_comments_summary"], hearing_id),
        )
        db.conn.commit()

    db.close()


@main.command()
@click.argument("drug_name")
@click.option("--summarize", is_flag=True, help="Generate AI summary of drug history")
@click.pass_context
def drug(ctx, drug_name, summarize):
    """Show all hearings related to a specific drug."""
    db = HearingDatabase(ctx.obj["db_path"])
    hearings = db.get_hearings(drug=drug_name, limit=100)

    if not hearings:
        console.print(f"[yellow]No hearings found mentioning '{drug_name}'")
        db.close()
        return

    console.print(f"\n[bold]Hearings mentioning '{drug_name}': {len(hearings)}\n")

    table = Table(show_header=True, header_style="bold cyan")
    table.add_column("State", width=5)
    table.add_column("Date", width=12)
    table.add_column("Title", width=55)
    table.add_column("Status", width=10)

    for h in hearings:
        table.add_row(h["state"], h["date"], h["title"][:55], h.get("status", ""))

    console.print(table)

    if summarize:
        from pdab_scraper.summarizer import summarize_drug_history
        with console.status(f"[bold green]Summarizing {drug_name} history..."):
            summary = summarize_drug_history(hearings, drug_name)
        console.print(Panel(Markdown(summary), title=f"{drug_name} - PDAB History", border_style="green"))

    db.close()


@main.command()
@click.pass_context
def stats(ctx):
    """Show database statistics."""
    db = HearingDatabase(ctx.obj["db_path"])
    s = db.get_stats()

    console.print(Panel(
        f"[bold]Total hearings:[/bold] {s['total_hearings']}\n"
        f"[bold]Total documents:[/bold] {s['total_documents']}\n\n"
        f"[bold]By state:[/bold]\n" +
        "\n".join(f"  {state}: {count}" for state, count in s.get("by_state", {}).items()) +
        "\n\n[bold]Last scraped:[/bold]\n" +
        "\n".join(f"  {state}: {ts}" for state, ts in s.get("last_scraped", {}).items()),
        title="PDAB Scraper Statistics",
        border_style="cyan",
    ))
    db.close()


@main.command()
@click.option("--interval", default=6, help="Hours between scrapes")
@click.option("--summarize", is_flag=True, help="Auto-summarize new hearings")
@click.pass_context
def daemon(ctx, interval, summarize):
    """Run as a continuous scraping daemon."""
    db = HearingDatabase(ctx.obj["db_path"])
    agent = PDABAgent(db=db, auto_summarize=summarize)

    console.print(f"[bold green]Starting PDAB scraping daemon")
    console.print(f"  Interval: every {interval} hours")
    console.print(f"  Auto-summarize: {summarize}")
    console.print(f"  Database: {db.db_path}")
    console.print(f"  Press Ctrl+C to stop\n")

    agent.run_continuous(interval_hours=interval)
    db.close()


if __name__ == "__main__":
    main()
