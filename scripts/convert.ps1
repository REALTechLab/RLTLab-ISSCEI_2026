param([string]$Root, [string[]]$Names)
$tplPath = Join-Path $Root 'worlds\55000-HAICHAU\55000-HAICHAU.sdf'
$tpl = [IO.File]::ReadAllText($tplPath)
foreach ($n in $Names) {
    $p = Join-Path $Root "worlds\55000-$n\55000-$n.sdf"
    $o = [IO.File]::ReadAllText($p)
    $m = @{}
    $m.cam   = [regex]::Match($o, '<camera_pose>0 0 ([\d.]+) ').Groups[1].Value
    $m.lat   = [regex]::Match($o, '<latitude_deg>([^<]+)<').Groups[1].Value
    $m.lon   = [regex]::Match($o, '<longitude_deg>([^<]+)<').Groups[1].Value
    $m.ele   = [regex]::Match($o, '<elevation>([^<]+)<').Groups[1].Value
    $m.size  = [regex]::Match($o, '<size>([-\d.]+ [-\d.]+ [-\d.]+)</size>').Groups[1].Value
    $m.tex   = [regex]::Match($o, '<texture>[\s\S]*?<size>([^<]+)</size>').Groups[1].Value
    $m.pos   = [regex]::Match($o, '<pos>([-\d.]+ [-\d.]+ [-\d.]+)</pos>(?![\s\S]*?DART)').Groups[1].Value
    if (-not $m.pos -or $m.pos -eq '0 0 0') {
        $all = [regex]::Matches($o, '<pos>([^<]+)</pos>') | ForEach-Object { $_.Groups[1].Value } | Where-Object { $_ -ne '0 0 0' }
        $m.pos = @($all)[0]
    }
    foreach ($k in $m.Keys) { if (-not $m[$k]) { throw "$n : missing $k" } }
    $xy = ($m.pos -split ' ')[0..1] -join ' '
    $incs = [regex]::Matches($o, '[ \t]*<include>[\s\S]*?</include>') | ForEach-Object { $_.Value }

    $c = $tpl.Replace('HAICHAU', $n)
    $c = $c.Replace('214.1m above', "$($m.cam)m above").Replace('0 0 214.1 0 1.3963', "0 0 $($m.cam) 0 1.3963")
    $c = $c.Replace('16.078691652164597', $m.lat).Replace('108.21459523792167', $m.lon).Replace('5.200000000000728', $m.ele)
    $c = $c.Replace('-53.91 -167.87 -5.14', $m.pos).Replace('-53.91 -167.87 0', "$xy 0")
    $c = $c.Replace('2552.89 5106.72 19.2', $m.size).Replace('<size>5106.72</size>', "<size>$($m.tex)</size>")
    if ($incs) {
        $block = "        </model>`r`n`r`n" + (($incs | ForEach-Object { $_ -replace "`r?`n", "`r`n" }) -join "`r`n`r`n") + "`r`n"
        $c = [regex]::Replace($c, '        </model>\r?\n(?=\r?\n\r?\n\r?\n        </model>)', $block.Replace('$', '$$'), 1)
    }
    [IO.File]::WriteAllText($p, $c)
    "{0}: cam={1} lat={2} lon={3} ele={4} size=[{5}] tex={6} pos=[{7}] includes={8}" -f $n, $m.cam, $m.lat, $m.lon, $m.ele, $m.size, $m.tex, $m.pos, @($incs).Count
}
