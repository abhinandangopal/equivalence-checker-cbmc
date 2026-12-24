void bubble_sort(int a[], int n)
{
  int i;
  int j;
  {
    i = 0;
    while (i < n)
    {
      {
        j = 0;
        while ((j + 1) < (n - i))
        {
          if (a[j] > a[j + 1])
          {
            int t = a[j];
            a[j] = a[j + 1];
            a[j + 1] = t;
          }
          j++;
        }

      }
      i++;
    }

  }
}


