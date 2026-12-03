using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace AetherSpark.Ingester.Persistence.Migrations
{
    /// <inheritdoc />
    public partial class FilingFilers : Migration
    {
        /// <inheritdoc />
        protected override void Up(MigrationBuilder migrationBuilder)
        {
            migrationBuilder.CreateTable(
                name: "filing_filers",
                schema: "ref",
                columns: table => new
                {
                    accession_no = table.Column<string>(type: "text", nullable: false),
                    cik = table.Column<long>(type: "bigint", nullable: false)
                },
                constraints: table =>
                {
                    table.PrimaryKey("PK_filing_filers", x => new { x.accession_no, x.cik });
                    table.CheckConstraint("ck_filing_filers_cik", "cik BETWEEN 1 AND 9999999999");
                    table.ForeignKey(
                        name: "FK_filing_filers_filings_accession_no",
                        column: x => x.accession_no,
                        principalSchema: "ref",
                        principalTable: "filings",
                        principalColumn: "accession_no",
                        onDelete: ReferentialAction.Restrict);
                });

            migrationBuilder.CreateIndex(
                name: "IX_filing_filers_cik",
                schema: "ref",
                table: "filing_filers",
                column: "cik");
        }

        /// <inheritdoc />
        protected override void Down(MigrationBuilder migrationBuilder)
        {
            migrationBuilder.DropTable(
                name: "filing_filers",
                schema: "ref");
        }
    }
}
