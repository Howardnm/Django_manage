document.addEventListener('DOMContentLoaded', function () {
    var node = document.getElementById('formula-price-trend-data');
    if (!node) return;

    var trendList = JSON.parse(node.textContent);
    var series = [];
    for (var i = 0; i < trendList.length; i++) {
        series.push({
            name: trendList[i].name,
            data: trendList[i].data,
            type: 'spline',
            tooltip: { valueDecimals: 2, pointFormat: '<b>¥{point.y:.2f}/kg</b>' }
        });
    }

    if (series.length === 0) return;

    Highcharts.stockChart('formula-price-trend-chart', {
        rangeSelector: {
            selected: 4,
            buttons: [{
                type: 'month',
                count: 1,
                text: '1月'
            }, {
                type: 'month',
                count: 3,
                text: '3月'
            }, {
                type: 'month',
                count: 6,
                text: '6月'
            }, {
                type: 'year',
                count: 1,
                text: '1年'
            }, {
                type: 'all',
                text: '全部'
            }]
        },

        title: {
            text: null
        },

        legend: {
            enabled: true,
            align: 'right',
            verticalAlign: 'top',
            layout: 'vertical'
        },

        xAxis: {
            max: new Date().getTime(),
            ordinal: false
        },

        plotOptions: {
            spline: {
                marker: {
                    enabled: true,
                    radius: 4,
                    fillColor: '#ffffff',
                    lineWidth: 2,
                    lineColor: null
                },
                dataLabels: {
                    enabled: true,
                    allowOverlap: false
                }
            }
        },

        series: series,
    });
});
