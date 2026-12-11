<?xml version="1.0" encoding="UTF-8"?>
<Form xmlVersion="20170720" releaseVersion="10.0.0">
<TableDataMap>
<TableData name="ds_kpi" class="com.fr.data.impl.DBTableData">
<Parameters>
<Parameter>
<Attributes name="region"/>
<O>
<![CDATA[华东]]></O>
</Parameter>
</Parameters>
<Attributes maxMemRowCount="-1"/>
<Connection class="com.fr.data.impl.NameDatabaseConnection">
<DatabaseName>
<![CDATA[FRDemo]]></DatabaseName>
</Connection>
<Query>
<![CDATA[SELECT region, SUM(amount) AS total_amt FROM sales WHERE region = '${region}' GROUP BY region]]></Query>
<PageQuery>
<![CDATA[]]></PageQuery>
</TableData>
</TableDataMap>
<Layout class="com.fr.form.ui.container.WBorderLayout">
<WidgetName name="form"/>
<WidgetAttr/>
<Center class="com.fr.form.ui.container.WAbsoluteBodyLayout">
<WidgetName name="body"/>
<WidgetAttr/>
<Widget class="com.fr.form.ui.container.WAbsoluteLayout$BoundsWidget">
<InnerWidget class="com.fr.form.ui.TextEditor">
<Listener event="afterinit">
<JavaScript class="com.fr.js.JavaScriptImpl">
<Parameters/>
<Content>
<![CDATA[var w = _g().getWidgetByName("region");
if (w && !w.getValue()) { w.setValue("华东"); }]]></Content>
</JavaScript>
</Listener>
<WidgetName name="region"/>
<WidgetAttr/>
</InnerWidget>
<BoundsAttr x="20" y="20" width="120" height="21"/>
</Widget>
<LCAttr vgap="0" hgap="0"/>
</Center>
</Layout>
</Form>
