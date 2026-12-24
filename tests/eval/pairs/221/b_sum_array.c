int sum_array(int a[], int n)
{
  int s = 0;
  int i;
  {
    i = 0;
    while (i < n)
    {
      s = s + a[i];
      i++;
    }

  }
  return s;
}


