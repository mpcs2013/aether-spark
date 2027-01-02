using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace AetherSpark.Ingester.Persistence.Migrations
{
    /// <inheritdoc />
    public partial class IssuersSic : Migration
    {
        /// <inheritdoc />
        protected override void Up(MigrationBuilder migrationBuilder)
        {
            migrationBuilder.AddColumn<string>(
                name: "sic",
                schema: "ref",
                table: "issuers",
                type: "text",
                nullable: true);

            migrationBuilder.AddCheckConstraint(
                name: "ck_issuers_sic",
                schema: "ref",
                table: "issuers",
                sql: "sic ~ '^[0-9]{4}$'");
        }

        /// <inheritdoc />
        protected override void Down(MigrationBuilder migrationBuilder)
        {
            migrationBuilder.DropCheckConstraint(
                name: "ck_issuers_sic",
                schema: "ref",
                table: "issuers");

            migrationBuilder.DropColumn(
                name: "sic",
                schema: "ref",
                table: "issuers");
        }
    }
}
