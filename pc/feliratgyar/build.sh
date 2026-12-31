# A valódi .NET-keretrendszer hivatkozási szerelvényeivel fordítunk: a Mono sajátjában egyes
# típusok (pl. Queue) máshol vannak, és az exe Windowson el sem indulna.
A=/usr/lib/mono/4.8-api
mcs -target:winexe -out:Feliratgyar.exe -platform:anycpu -nostdlib -noconfig Motor.cs Varolista.cs Felho.cs Ablak.cs $(for d in mscorlib System System.Core System.Windows.Forms System.Drawing System.Web.Extensions System.Security; do echo -r:$A/$d.dll; done)
