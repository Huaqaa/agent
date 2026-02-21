"""
Timesheet Summarization Tool

Processes employee work hour logs and generates visual summary reports with embedded charts.

Expected Input Format (Excel/CSV):
- employee_id: Employee identifier (string)
- employee_name: Full name
- category: Work category/project name
- hours: Work hours (numeric)
- log_date: Date of work (optional)

Output:
- Excel file with:
  * Total hours per employee
  * Category breakdown with percentages
  * Embedded bar charts showing time distribution per employee
"""

import re
import io
import pandas as pd
import matplotlib
import matplotlib.pyplot as plt
from openpyxl import load_workbook
from openpyxl.styles import Alignment
from openpyxl.drawing.image import Image as XLImage
from openpyxl.drawing.spreadsheet_drawing import OneCellAnchor
from openpyxl.drawing.xdr import XDRPositiveSize2D

# Font configuration for Chinese character support (if needed)
try:
    matplotlib.font_manager.fontManager.addfont(r"/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")
    matplotlib.rc('font', family="Microsoft JhengHei")
except:
    # Fallback to default font if Chinese font not available
    pass

plt.rcParams['axes.unicode_minus'] = False

def generate_timesheet_summary(
    data: pd.DataFrame, 
    output_filename: str = "demo_output.xlsx",
    col_width: int = 50,
    generate_chart: bool = True
) -> pd.DataFrame:
    """
    Generate employee timesheet summary with visual breakdowns.
    
    Args:
        data: Input DataFrame containing timesheet data
        output_filename: Path for output Excel file
        col_width: Column width for category breakdown column
        generate_chart: Whether to generate embedded bar charts
        
    Returns:
        Summary DataFrame with employee totals and category breakdowns
        
    Expected columns in input data:
        - employee_id: Employee identifier
        - employee_name: Full name
        - category: Work category
        - hours: Work hours (numeric)
    """
    
    # Parse header (handle multi-row headers from Excel exports)
    df = data.iloc[1:].copy()
    df.columns = data.iloc[0]
    
    # Remove duplicate header rows (common in merged Excel sheets)
    header_mask = (
        df["employee_id"].astype(str).eq("employee_id") | 
        df['employee_name'].astype(str).eq('employee_name') |
        df['category'].astype(str).eq('category')
    )
    
    if isinstance(header_mask, bool):
        header_mask = pd.Series(False, index=df.index)
    
    df = df.loc[~header_mask].copy()
    
    # Convert hours to numeric
    df['hours'] = pd.to_numeric(df['hours'], errors='coerce').fillna(0.0)
    
    # Calculate total hours per employee
    totals = (
        df.groupby(["employee_id", "employee_name"], as_index=False)["hours"]
        .sum()
        .rename(columns={"hours": "total_hours"})
    )
    
    # Calculate hours per category per employee
    per_category = df.groupby(
        ['employee_id', 'employee_name', 'category'], 
        as_index=False
    )['hours'].sum()
    
    def sort_categories(name: str) -> tuple:
        """Sort categories: alphabetical by default"""
        return (0, name)
    
    def build_category_breakdown(group: pd.DataFrame) -> str:
        """
        Build formatted string showing category breakdown with percentages.
        
        Format: "Category - XXhrs - XX.X%"
        """
        total = group['hours'].sum()
        if total <= 0:
            return ""
        
        # Sort categories
        group = group.sort_values(by='category', key=lambda s: s.map(sort_categories))
        
        parts = [
            f"{row['category']} - {row['hours']:.0f}hrs - {row['hours'] / total * 100:.1f}%"
            for _, row in group.iterrows()
        ]
        return "\n".join(parts)
    
    # Helper functions for Excel formatting
    def px_to_col_width(px: int) -> float:
        """Convert pixels to Excel column width units"""
        return max(8, (px - 5) / 6.5)
    
    def points_to_EMU(points: float) -> int:
        """Convert points to EMU (English Metric Units)"""
        return int(points * 12700)
    
    def pixels_to_EMU(pixels: int) -> int:
        """Convert pixels to EMU"""
        return int(pixels * 9525)
    
    # Generate category breakdown text
    category_breakdown = (
        per_category.groupby(['employee_id', 'employee_name'])
        .apply(build_category_breakdown, include_groups=False)
        .reset_index(name="category_breakdown")
    )
    
    # Merge totals with breakdown
    summary = totals.merge(
        category_breakdown, 
        on=['employee_id', 'employee_name'], 
        how='left'
    )[['employee_id', 'employee_name', 'total_hours', 'category_breakdown']]
    
    summary["chart"] = ""  # Placeholder column for charts
    
    # Export to Excel with formatting
    if output_filename:
        uniform_row_height = 0
        
        if generate_chart:
            # Calculate uniform row height for charts
            H_PX = 600  # Chart height in pixels
            image_height_points = (H_PX / 96.0) * 72.0
            max_lines = summary['category_breakdown'].str.count('\n').max() + 1
            text_height_points = max_lines * 14.5
            uniform_row_height = max(image_height_points, text_height_points) + 10
        
        # Write initial Excel file
        summary.to_excel(output_filename, index=False, sheet_name="Sheet1")
        
        # Load workbook for formatting
        wb = load_workbook(output_filename)
        ws = wb["Sheet1"]
        
        # Format header row
        header_alignment = Alignment(horizontal='center', vertical='center')
        for cell in ws[1]:
            cell.alignment = header_alignment
        
        # Set column width for category breakdown
        ws.column_dimensions["D"].width = col_width
        
        if generate_chart:
            W_PX, DPI = 800, 150  # Chart width and DPI
            ws.column_dimensions['E'].width = px_to_col_width(W_PX)
            
            # Alignment settings
            top_left_alignment = Alignment(vertical='top', horizontal='left')
            top_left_wrap_alignment = Alignment(
                vertical='top', 
                horizontal='left', 
                wrap_text=True
            )
            
            # Process each employee row
            for r in range(2, ws.max_row + 1):
                # Set uniform row height
                if uniform_row_height > 0:
                    ws.row_dimensions[r].height = uniform_row_height
                
                # Apply alignment
                for col_letter in ['A', 'B', 'C']:
                    ws[f'{col_letter}{r}'].alignment = top_left_alignment
                ws[f'D{r}'].alignment = top_left_wrap_alignment
                
                # Extract data for chart
                name = ws[f"B{r}"].value
                total_hours = ws[f"C{r}"].value
                breakdown_text = ws[f"D{r}"].value or ""
                
                # Parse category breakdown
                labels, percents = [], []
                for line in str(breakdown_text).splitlines():
                    m = re.match(
                        r"(.+?)\s*-\s*([\d.]+)hrs\s*-\s*([\d.]+)%", 
                        line.strip()
                    )
                    if m:
                        labels.append(m.group(1).strip())
                        percents.append(float(m.group(3)))
                
                if not labels:
                    continue
                
                # Generate bar chart
                fig = plt.figure(figsize=(W_PX / DPI, H_PX / DPI), dpi=DPI)
                ax = fig.add_axes([0.12, 0.32, 0.85, 0.58])
                ax.bar(range(len(labels)), percents)
                
                th = float(total_hours) if total_hours not in (None, "") else 0.0
                ax.set_title(f"{name} - Total Hours: {th:.0f}", fontsize=8)
                ax.set_xlabel("Category", fontsize=8)
                ax.set_ylabel("Percentage of Total Hours (%)", fontsize=8)
                ax.tick_params(axis='x', labelsize=7)
                ax.tick_params(axis='y', labelsize=8)
                ax.set_xticks(range(len(labels)))
                ax.set_xticklabels(labels, rotation=40, ha="right")
                ax.margins(x=0.02)
                
                # Save chart to buffer
                buf = io.BytesIO()
                fig.savefig(buf, format="png", dpi=DPI)
                plt.close(fig)
                buf.seek(0)
                
                # Insert image into Excel
                img = XLImage(buf)
                ws.add_image(img, f"E{r}")
                
                # Position image with precise anchor
                y_offset_points = (uniform_row_height - image_height_points) / 2
                y_offset_emu = points_to_EMU(y_offset_points) if y_offset_points > 0 else 0
                img_width_emu = pixels_to_EMU(W_PX)
                img_height_emu = pixels_to_EMU(H_PX)
                
                col_idx = 4  # Column E (0-indexed)
                row_idx = r - 1  # Row index (0-indexed)
                
                # Create custom anchor for precise positioning
                anchor = OneCellAnchor()
                anchor._from.col = col_idx
                anchor._from.row = row_idx
                anchor._from.colOff = pixels_to_EMU(10)  # 10px left margin
                anchor._from.rowOff = y_offset_emu
                anchor.ext = XDRPositiveSize2D(img_width_emu, img_height_emu)
                ws._images[-1].anchor = anchor
        
        # Save formatted workbook
        wb.save(output_filename)
    
    return summary


# Alias for backward compatibility
make_summary = generate_timesheet_summary