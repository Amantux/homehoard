# Reports, import and export

## Reports

Open **Reports** in the sidebar.

| Report | Use it to |
|---|---|
| Inventory valuation & insurance summary | show your insurer what you own and what it is worth |
| Needs attention | see late loans, overdue maintenance and low stock |
| Missing information | find items without a price, photo or location |
| Expired and expiring warranties | claim a repair in time |

You can print each report, save it as a PDF or export it as a CSV file. The valuation report has a filter for
one location or one label.

![The valuation report](../screenshots/report.png)

**The total looks too low?** The value is the purchase price × the quantity. Items without a price count as 0,
and the report says how many there are.

## Import a list

1. Open **Database** and select **Import CSV**.
2. HomeHoard shows how it reads each column, and the rows that it skips. Nothing has changed yet.
3. Select **Import … items**.
4. If the result is wrong, select **Undo import** before you reload the page. The imported items go to
   the Trash. New locations and labels stay.

**Your own list** needs one column with the title **Name**. It can also have Quantity, Location, Labels and
Price. Put a semicolon between two labels:

```csv
Name,Quantity,Location,Labels,Price
Family tent,1,Attic,Camping;Summer,240
AA batteries,12,Kitchen,,
```

For more columns, select **Sample CSV**.

**From homebox:** export a CSV file in homebox and import it. HomeHoard reads the `HB.*` columns. Photos and
files are not in a CSV file.

## Export

**Database → Export CSV** writes all your items to a file for a spreadsheet. It does not contain photos, and it
omits hidden items while the vault is locked. It is **not a backup**. See
[Backup and restore](Backup-and-Restore.md).
