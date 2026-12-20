# Copyright (C) 2018 Alexander Seiler
#
#
# This file is part of plugin.video.srfplaytvhu.
#
# plugin.video.srfplaytvhu is free software: you can redistribute it and/or
# modify it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# plugin.video.srfplaytvhu is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with plugin.video.srfplaytvhu.
# If not, see <http://www.gnu.org/licenses/>.

from resources.lib import srfplaytv

if __name__ == "__main__":
    # Automatikus VPN-váltás (VPN-váltó / OpenVPN); a beállításokban kikapcsolható
    try:
        import vpnvalto
    except ImportError:
        vpnvalto = None
    if vpnvalto is None or vpnvalto.kiegeszito_indul("CH"):
        srfplaytv.run()
