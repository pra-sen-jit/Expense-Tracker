"""Flask web application for the personal expense tracker."""

import logging
import os
from datetime import date
from decimal import Decimal, InvalidOperation

from dotenv import load_dotenv
from flask import Flask, flash, redirect, render_template, request, url_for
from psycopg2 import Error

from db import DatabaseManager

load_dotenv()
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger(__name__)

app = Flask(__name__)
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "local-development-key")


@app.after_request
def disable_browser_caching(response):
    """Ensure dashboard data is fetched from the current server process."""
    if request.path in ("/", "/queries", "/analytics"):
        response.headers["Cache-Control"] = "no-store"
    return response


database_url = os.getenv("DATABASE_URL")
if not database_url:
    raise RuntimeError("DATABASE_URL environment variable is not set.")

db_manager = DatabaseManager(database_url)


def _period_bounds(selected_month: str) -> tuple[str, str, str]:
    """Validate a YYYY-MM month and return start, exclusive end, and label."""
    try:
        year, month = (int(value) for value in selected_month.split("-"))
        start = date(year, month, 1)
    except (AttributeError, ValueError):
        raise ValueError("Choose a valid month.")
    end = date(year + (month == 12), 1 if month == 12 else month + 1, 1)
    return start.isoformat(), end.isoformat(), start.strftime("%B %Y")


def _year_bounds(selected_month: str) -> tuple[str, str]:
    """Return the full calendar-year bounds for a selected YYYY-MM month."""
    try:
        year = int(selected_month.split("-")[0])
        start = date(year, 1, 1)
        end = date(year + 1, 1, 1)
    except (AttributeError, ValueError):
        raise ValueError("Choose a valid month.")
    return start.isoformat(), end.isoformat()


def _amount(value: str) -> Decimal:
    """Parse a positive currency amount."""
    try:
        amount = Decimal(value)
    except (InvalidOperation, TypeError):
        raise ValueError("Amount must be a valid number.")
    if amount <= 0:
        raise ValueError("Amount must be greater than zero.")
    return amount


@app.template_filter("currency")
def currency(value: Decimal | None) -> str:
    return f"₹{(value or 0):,.2f}"


@app.route("/", methods=["GET", "POST"])
def dashboard():
    if request.method == "POST":
        try:
            db_manager.insert_expense(
                request.form["expense_date"],
                _amount(request.form["amount"]),
                request.form["category"].strip(),
                request.form["payment_method"].strip(),
                request.form.get("description", "").strip() or None,
                request.form.get("notes", "").strip() or None,
            )
            flash("Expense added successfully.", "success")
        except (KeyError, ValueError) as exc:
            flash(str(exc), "error")
        except Error:
            logger.exception("Could not add expense")
            flash("The expense could not be saved. Please try again.", "error")
        return redirect(url_for("dashboard", month=request.form.get("month")))

    month = request.args.get("month", date.today().strftime("%Y-%m"))
    try:
        start, end, month_label = _period_bounds(month)
        data = db_manager.get_dashboard_data(start, end)
        year_start, year_end = _year_bounds(month)
        monthly_cashflow = db_manager.get_monthly_cashflow_by_year(
            year_start, year_end
        )
    except (ValueError, Error):
        logger.exception("Could not load dashboard")
        flash("Choose a valid month and verify the database connection.", "error")
        month = date.today().strftime("%Y-%m")
        start, end, month_label = _period_bounds(month)
        data = db_manager.get_dashboard_data(start, end)
        year_start, year_end = _year_bounds(month)
        monthly_cashflow = db_manager.get_monthly_cashflow_by_year(
            year_start, year_end
        )
    category_labels = [row[0] for row in data["categories"]]
    category_values = [float(row[1]) for row in data["categories"]]
    monthly_map = {row[0]: row for row in monthly_cashflow}
    return render_template(
        "dashboard.html",
        data=data,
        month=month,
        month_label=month_label,
        chart_year=month[:4],
        category_labels=category_labels,
        category_values=category_values,
        monthly_labels=["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                        "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
        monthly_expenses=[float(monthly_map[index][1] or 0)
                          for index in range(1, 13)],
        monthly_income=[float(monthly_map[index][2] or 0)
                        for index in range(1, 13)],
    )


@app.route("/income", methods=["POST"])
def add_income():
    try:
        source = request.form["source"].strip()
        if not source:
            raise ValueError("Source is required.")
        db_manager.insert_income(
            request.form["income_date"],
            _amount(request.form["amount"]),
            source,
            request.form.get("category", "Other income").strip() or "Other income",
            request.form.get("description", "").strip() or None,
            request.form.get("notes", "").strip() or None,
        )
        flash("Income added successfully.", "success")
    except (KeyError, ValueError) as exc:
        flash(str(exc), "error")
    except Error:
        logger.exception("Could not add income")
        flash("The income could not be saved. Please try again.", "error")
    return redirect(url_for("dashboard", month=request.form.get("month")))


@app.route("/queries", methods=["GET", "POST"])
def queries():
    query = request.form.get("query", "") if request.method == "POST" else ""
    results = []
    error = None
    if request.method == "POST":
        try:
            results = db_manager.execute_query(query)
        except (ValueError, Error) as exc:
            logger.warning("Read-only query rejected or failed: %s", exc)
            error = str(exc)
        except Exception:
            logger.exception("Unexpected query dashboard error")
            error = "The query could not be executed."
    columns = list(results[0].keys()) if results else []
    return render_template("queries.html", query=query, results=results,
                           columns=columns, error=error)


@app.route("/analytics")
def analytics():
    selected_year = request.args.get("year", str(date.today().year))
    selected_category = request.args.get("category", "")
    try:
        year = int(selected_year)
        if year < 2000 or year > 2100:
            raise ValueError
        categories = db_manager.get_expense_categories()
        if not categories:
            selected_category = ""
            trajectory = [(month, Decimal("0")) for month in range(1, 13)]
        else:
            if selected_category not in categories:
                selected_category = categories[0]
            trajectory = db_manager.get_expense_category_trajectory(
                year, selected_category
            )
        lifetime = db_manager.get_lifetime_summary()
        lifetime_categories = db_manager.get_lifetime_expenses_by_category()
    except (ValueError, Error):
        logger.exception("Could not load lifetime analytics")
        flash("Could not load lifetime analytics. Please try again.", "error")
        year = date.today().year
        categories = []
        selected_category = ""
        trajectory = [(month, Decimal("0")) for month in range(1, 13)]
        lifetime = {
            "income_total": Decimal("0"),
            "expense_total": Decimal("0"),
            "net_balance": Decimal("0"),
        }
        lifetime_categories = []
    return render_template(
        "analytics.html",
        lifetime=lifetime,
        lifetime_category_labels=[
            row["category"] for row in lifetime_categories
        ],
        lifetime_category_values=[
            float(row["total"] or 0) for row in lifetime_categories
        ],
        categories=categories,
        selected_category=selected_category,
        selected_year=year,
        monthly_labels=["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                        "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
        trajectory_values=[float(row[1] or 0) for row in trajectory],
    )


if __name__ == "__main__":
    app.run(
        debug=os.getenv("FLASK_DEBUG", "").lower() == "true",
        host=os.getenv("FLASK_HOST", "127.0.0.1"),
        port=int(os.getenv("FLASK_PORT", "5000")),
    )
